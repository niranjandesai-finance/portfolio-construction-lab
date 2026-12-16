"""
sectors.py — NSE sector performance (returns, momentum, relative strength,
a sector-rotation map) plus a fundamentals+technicals deep dive on 3 large
caps in each of 8 sectors. Writes docs/data/sectors-data.json / .js.
Standalone pipeline (own failure domain), same stale-fallback design as
markets.py — see pipeline/common.py for the shared plumbing.

Sources:
  - Sector indices & stock prices/history: Yahoo Finance's public chart API
    (no auth), same as markets.py.
  - Per-stock fundamentals (revenue/earnings growth, FCF, ROE, total debt,
    beta, P/E, PEG, market cap): Yahoo Finance's quoteSummary API. Unlike
    the chart API this one *is* auth-gated ("Invalid Crumb" on a bare
    request) but the standard public crumb handshake — GET fc.yahoo.com to
    seed a cookie, then GET /v1/test/getcrumb — works with a plain
    `requests.Session()` and needs no account or key. Verified directly
    against several NSE tickers (incl. a bank, where some fields such as
    free cash flow are legitimately absent) before building this pipeline.
  - WACC inputs (risk-free rate, India equity risk premium): read from this
    same repo's own docs/data/markets-data.json (RBI's 10Y G-sec yield and
    Damodaran's India ERP, already fetched by markets.py) rather than
    re-scraping those sources a second time. Falls back to a documented
    constant if that file is missing or stale.
"""

import sys
import time
import traceback
from pathlib import Path

import pandas as pd

from common import http_get, new_session, now_utc, run_pipeline

OUT_JSON = Path(__file__).resolve().parent.parent / "docs" / "data" / "sectors-data.json"
OUT_JS = Path(__file__).resolve().parent.parent / "docs" / "data" / "sectors-data.js"
MARKETS_JSON = Path(__file__).resolve().parent.parent / "docs" / "data" / "markets-data.json"

SESSION = new_session()

# ---------------------------------------------------------------------------
# Sector universe: 8 sectors named by the site, each a tracked NSE sector
# index plus 3 large-cap constituents for the deep dive.
# ---------------------------------------------------------------------------

SECTORS = {
    "banks": {
        "label": "Banks", "index_ticker": "^NSEBANK", "index_name": "Nifty Bank",
        "stocks": [("HDFCBANK.NS", "HDFC Bank"), ("ICICIBANK.NS", "ICICI Bank"), ("SBIN.NS", "State Bank of India")],
    },
    "it": {
        "label": "IT", "index_ticker": "^CNXIT", "index_name": "Nifty IT",
        "stocks": [("TCS.NS", "Tata Consultancy Services"), ("INFY.NS", "Infosys"), ("HCLTECH.NS", "HCL Technologies")],
    },
    "pharma": {
        "label": "Pharma", "index_ticker": "^CNXPHARMA", "index_name": "Nifty Pharma",
        "stocks": [("SUNPHARMA.NS", "Sun Pharmaceutical"), ("DRREDDY.NS", "Dr Reddy's Laboratories"), ("CIPLA.NS", "Cipla")],
    },
    "fmcg": {
        "label": "FMCG", "index_ticker": "^CNXFMCG", "index_name": "Nifty FMCG",
        "stocks": [("HINDUNILVR.NS", "Hindustan Unilever"), ("ITC.NS", "ITC"), ("NESTLEIND.NS", "Nestle India")],
    },
    "auto": {
        "label": "Auto", "index_ticker": "^CNXAUTO", "index_name": "Nifty Auto",
        "stocks": [("MARUTI.NS", "Maruti Suzuki"), ("TMPV.NS", "Tata Motors Passenger Vehicles"), ("M&M.NS", "Mahindra & Mahindra")],
    },
    "metals": {
        "label": "Metals", "index_ticker": "^CNXMETAL", "index_name": "Nifty Metal",
        "stocks": [("TATASTEEL.NS", "Tata Steel"), ("JSWSTEEL.NS", "JSW Steel"), ("HINDALCO.NS", "Hindalco Industries")],
    },
    "energy": {
        "label": "Energy", "index_ticker": "^CNXENERGY", "index_name": "Nifty Energy",
        "stocks": [("RELIANCE.NS", "Reliance Industries"), ("ONGC.NS", "Oil & Natural Gas Corp"), ("NTPC.NS", "NTPC")],
    },
    "infra": {
        "label": "Infra", "index_ticker": "^CNXINFRA", "index_name": "Nifty Infrastructure",
        "stocks": [("LT.NS", "Larsen & Toubro"), ("ADANIPORTS.NS", "Adani Ports & SEZ"), ("ULTRACEMCO.NS", "UltraTech Cement")],
    },
}
NIFTY_TICKER = "^NSEI"

RETURN_WINDOWS = {"1w": 5, "1m": 21, "3m": 63, "6m": 126, "1y": 252}

# Documented, disclosed-in-the-UI assumptions for the WACC estimate (shown
# next to the formula itself — see docs/index.html's Sectors `<details>`).
INDIA_CORP_TAX_RATE = 0.2517   # Section 115BAA concessional regime: 22% + 10% surcharge + 4% cess
CREDIT_SPREAD_OVER_RF = 0.015  # flat 150bps assumption for large-cap, investment-grade NSE borrowers
FALLBACK_RF = 0.0700           # used only if markets-data.json's G-sec yield can't be read
FALLBACK_ERP = 0.0700          # used only if markets-data.json's Damodaran ERP can't be read


# ---------------------------------------------------------------------------
# Yahoo chart API — quote + daily history (no auth; same endpoint markets.py
# already relies on).
# ---------------------------------------------------------------------------

def yahoo_chart(ticker, rng="2y", interval="1d"):
    last_exc = None
    for host in ("query1.finance.yahoo.com", "query2.finance.yahoo.com"):
        try:
            url = f"https://{host}/v8/finance/chart/{ticker}"
            r = http_get(SESSION, url, params={"range": rng, "interval": interval}, retries=2, timeout=20)
            payload = r.json()
            result = (payload.get("chart") or {}).get("result")
            if not result:
                raise RuntimeError((payload.get("chart") or {}).get("error") or "empty chart result")
            return result[0]
        except Exception as exc:
            last_exc = exc
            continue
    raise last_exc


def daily_closes(ticker, rng="2y"):
    """Ascending list of daily closes (None gaps dropped) for a ticker."""
    chart = yahoo_chart(ticker, rng=rng, interval="1d")
    closes = chart["indicators"]["quote"][0]["close"]
    closes = [c for c in closes if c is not None]
    if len(closes) < 30:
        raise RuntimeError(f"too few daily closes for {ticker} ({len(closes)})")
    return closes


# ---------------------------------------------------------------------------
# Technical indicators (pure pandas; no extra dependency)
# ---------------------------------------------------------------------------

def technicals(closes):
    s = pd.Series(closes, dtype="float64")
    sma50 = s.rolling(50).mean().iloc[-1] if len(s) >= 50 else None
    sma200 = s.rolling(200).mean().iloc[-1] if len(s) >= 200 else None

    delta = s.diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)
    avg_gain = gain.ewm(alpha=1 / 14, min_periods=14, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1 / 14, min_periods=14, adjust=False).mean()
    rs = avg_gain / avg_loss.replace(0, pd.NA)
    rsi = 100 - (100 / (1 + rs))
    rsi14 = rsi.iloc[-1] if len(s) >= 15 else None

    ema12 = s.ewm(span=12, adjust=False).mean()
    ema26 = s.ewm(span=26, adjust=False).mean()
    macd_line = ema12 - ema26
    signal_line = macd_line.ewm(span=9, adjust=False).mean()
    hist = macd_line - signal_line

    def f(x):
        return round(float(x), 4) if x is not None and pd.notna(x) else None

    return {
        "last_close": f(s.iloc[-1]),
        "sma50": f(sma50), "sma200": f(sma200),
        "rsi14": f(rsi14),
        "macd": f(macd_line.iloc[-1]), "macd_signal": f(signal_line.iloc[-1]), "macd_hist": f(hist.iloc[-1]),
    }


def window_return(closes, n):
    if len(closes) <= n:
        return None
    return (closes[-1] / closes[-1 - n]) - 1.0


def returns_block(closes):
    return {k: (round(window_return(closes, n), 6) if window_return(closes, n) is not None else None)
            for k, n in RETURN_WINDOWS.items()}


# ---------------------------------------------------------------------------
# Yahoo quoteSummary — fundamentals (auth-gated; crumb handshake)
# ---------------------------------------------------------------------------

_crumb_cache = {"crumb": None, "ts": 0}


def get_crumb():
    if _crumb_cache["crumb"] and (time.time() - _crumb_cache["ts"]) < 600:
        return _crumb_cache["crumb"]
    try:
        SESSION.get("https://fc.yahoo.com", timeout=15)  # seeds a cookie; a 404 here is normal
    except Exception:
        pass
    r = http_get(SESSION, "https://query1.finance.yahoo.com/v1/test/getcrumb", retries=2, timeout=15)
    crumb = r.text.strip()
    if not crumb or "<html" in crumb.lower():
        raise RuntimeError("could not obtain a Yahoo crumb")
    _crumb_cache["crumb"] = crumb
    _crumb_cache["ts"] = time.time()
    return crumb


def fetch_fundamentals(ticker):
    crumb = get_crumb()
    url = f"https://query2.finance.yahoo.com/v10/finance/quoteSummary/{ticker}"
    modules = "financialData,defaultKeyStatistics,summaryDetail"
    r = http_get(SESSION, url, params={"modules": modules, "crumb": crumb}, retries=2, timeout=20)
    results = r.json().get("quoteSummary", {}).get("result")
    if not results:
        raise RuntimeError(f"empty quoteSummary for {ticker}")
    d = results[0]
    fd = d.get("financialData", {}) or {}
    ks = d.get("defaultKeyStatistics", {}) or {}
    sd = d.get("summaryDetail", {}) or {}

    def raw(block, key):
        v = block.get(key)
        return v.get("raw") if isinstance(v, dict) else None

    return {
        "revenue_growth": raw(fd, "revenueGrowth"),
        "earnings_growth": raw(fd, "earningsGrowth"),
        "free_cash_flow": raw(fd, "freeCashflow"),
        "return_on_equity": raw(fd, "returnOnEquity"),
        "total_debt": raw(fd, "totalDebt"),
        "total_cash": raw(fd, "totalCash"),
        "beta": raw(ks, "beta"),
        "peg_ratio": raw(ks, "pegRatio"),
        "trailing_pe": raw(sd, "trailingPE"),
        "forward_pe": raw(sd, "forwardPE"),
        "market_cap": raw(sd, "marketCap"),
    }


# ---------------------------------------------------------------------------
# WACC inputs — read from this repo's own markets-data.json when possible
# ---------------------------------------------------------------------------

def load_wacc_inputs():
    try:
        import json
        d = json.loads(MARKETS_JSON.read_text(encoding="utf-8"))
        rf = d.get("rbi", {}).get("rates", {}).get("gsec_10y_fbil")
        erp = d.get("damodaran", {}).get("india_total_erp")
        rf = (rf / 100.0) if rf is not None else FALLBACK_RF
        erp = (erp / 100.0) if erp is not None else FALLBACK_ERP
        return rf, erp
    except Exception:
        return FALLBACK_RF, FALLBACK_ERP


def compute_wacc(beta, market_cap, total_debt, rf, erp):
    if beta is None or market_cap is None or total_debt is None or market_cap <= 0:
        return None
    equity, debt = float(market_cap), float(total_debt)
    total = equity + debt
    if total <= 0:
        return None
    cost_of_equity = rf + beta * erp
    cost_of_debt_pretax = rf + CREDIT_SPREAD_OVER_RF
    cost_of_debt_after_tax = cost_of_debt_pretax * (1 - INDIA_CORP_TAX_RATE)
    wacc = (equity / total) * cost_of_equity + (debt / total) * cost_of_debt_after_tax
    return round(wacc, 6)


# ---------------------------------------------------------------------------
# Sector performance block (returns, momentum, RS, rotation map)
# ---------------------------------------------------------------------------

def fetch_sector_performance():
    nifty_closes = daily_closes(NIFTY_TICKER)
    nifty_returns = returns_block(nifty_closes)

    def rs_ratio(sector_closes, lag=0):
        """Sector cumulative 3m return vs Nifty's, indexed to 100, optionally
        evaluated `lag` trading days in the past (for the momentum leg)."""
        s = sector_closes[:-lag] if lag else sector_closes
        n = nifty_closes[:-lag] if lag else nifty_closes
        sr, nr = window_return(s, 63), window_return(n, 63)
        if sr is None or nr is None:
            return None
        return 100.0 * (1 + sr) / (1 + nr)

    out, failed = {}, []
    for key, meta in SECTORS.items():
        try:
            closes = daily_closes(meta["index_ticker"])
            rets = returns_block(closes)
            rs_now = rs_ratio(closes, lag=0)
            rs_prior = rs_ratio(closes, lag=21)
            momentum = round(rs_now - rs_prior, 4) if (rs_now is not None and rs_prior is not None) else None
            if rs_now is None or momentum is None:
                quadrant = None
            elif rs_now >= 100 and momentum >= 0:
                quadrant = "Leading"
            elif rs_now >= 100 and momentum < 0:
                quadrant = "Weakening"
            elif rs_now < 100 and momentum < 0:
                quadrant = "Lagging"
            else:
                quadrant = "Improving"
            out[key] = {
                "label": meta["label"], "index_name": meta["index_name"], "index_ticker": meta["index_ticker"],
                "returns": rets,
                "relative_strength_vs_nifty_3m": round(rs_now, 3) if rs_now is not None else None,
                "momentum": momentum,
                "quadrant": quadrant,
            }
        except Exception as exc:
            failed.append(key)
            print(f"  ~ sector {key} failed: {exc}", file=sys.stderr)
        time.sleep(0.2)

    if not out:
        raise RuntimeError("no sector indices resolved")
    return {
        "sectors": out, "nifty_returns": nifty_returns,
        "source": "Yahoo Finance (NSE sector indices, daily closes)",
        "as_of": now_utc(), "partial": bool(failed),
        "note": "Relative strength = sector's trailing-3-month return divided by Nifty 50's, indexed to 100. "
                "Momentum = that ratio now minus the same ratio 1 month ago. Quadrants follow the standard "
                "relative-rotation-graph convention: Leading (RS>=100, improving), Weakening (RS>=100, fading), "
                "Lagging (RS<100, fading), Improving (RS<100, improving).",
    }


# ---------------------------------------------------------------------------
# Deep dive block (24 stocks: fundamentals + technicals + WACC)
# ---------------------------------------------------------------------------

def fetch_deep_dive():
    rf, erp = load_wacc_inputs()
    out, failed = {}, []
    for sector_key, meta in SECTORS.items():
        stocks = {}
        for ticker, name in meta["stocks"]:
            try:
                closes = daily_closes(ticker)
                tech = technicals(closes)
                fund = fetch_fundamentals(ticker)
                wacc = compute_wacc(fund.get("beta"), fund.get("market_cap"), fund.get("total_debt"), rf, erp)
                stocks[ticker] = {"name": name, **tech, **fund, "wacc": wacc}
            except Exception as exc:
                failed.append(ticker)
                print(f"  ~ deep-dive {ticker} failed: {exc}", file=sys.stderr)
            time.sleep(0.25)
        if stocks:
            out[sector_key] = {"label": meta["label"], "stocks": stocks}
    if not out:
        raise RuntimeError("no deep-dive stocks resolved")
    return {
        "sectors": out,
        "wacc_inputs": {"risk_free_rate": round(rf, 4), "india_erp": round(erp, 4),
                        "tax_rate": INDIA_CORP_TAX_RATE, "credit_spread": CREDIT_SPREAD_OVER_RF},
        "source": "Yahoo Finance (quoteSummary fundamentals + chart history); WACC computed in this pipeline",
        "as_of": now_utc(), "partial": bool(failed), "failed": failed,
        "note": "Growth/FCF/ROE/beta/market cap/debt from Yahoo Finance. Moving averages, RSI(14) and MACD(12,26,9) "
                "computed here from 2 years of daily closes. WACC is a CAPM-based estimate, not a reported figure — "
                "see the formula panel for the exact assumptions (India risk-free rate, equity risk premium, tax "
                "rate and credit spread).",
    }


BLOCKS = [
    ("performance", fetch_sector_performance),
    ("deep_dive", fetch_deep_dive),
]


def main():
    return run_pipeline(BLOCKS, OUT_JSON, OUT_JS, "SECTORS_DATA", "pipeline/sectors.py")


if __name__ == "__main__":
    sys.exit(main())
