"""
markets.py — fetches everything shown on the "Markets" tab (a broad, free,
Indian-markets terminal) and writes docs/data/markets-data.json /
.js. Runs standalone from the portfolio-construction pipeline (market.py /
build_data.py): different data, different schedule, separate failure domain.

Design: every block is fetched independently and wrapped in try/except. A
block that fails keeps whatever the *previous* successful run wrote (status
"stale") instead of blanking the tab; only a block that has never once
succeeded is "error" (empty). Nothing here can fail the whole pipeline — the
worst case is a tab full of "stale" badges, never a crash.

Sources (each cited again in the JSON itself and on the page):
  - NSE/BSE indices, sector indices, India VIX, FX, commodities, global
    indices, individual stock quotes, US 10Y: Yahoo Finance's public chart
    API, called directly with `requests` (no key, no SDK — a known
    yfinance/crumb-auth quirk made the yfinance package itself unreliable
    in testing, so this pipeline talks to the JSON endpoint straight).
    NSE's own live API is bot-protected and unreliable from a cloud
    scheduler, so this pipeline does not depend on it for quotes.
  - NSE stock universe (for quotes/search/movers): the symbol list NSE
    itself publishes (archives.nseindia.com CSVs of the Nifty 50 / Nifty
    Next 50), with a hardcoded fallback list if that CSV fetch fails.
  - RBI policy rates, reserve ratios, T-bill yields and the FBIL 10Y G-sec
    par yield: RBI's National Summary Data Page (the official IMF
    SDDS/NSDP page) — a plain HTML table, no key, no JavaScript.
  - Aswath Damodaran's India equity/country risk premium and the US implied
    ERP: NYU Stern, pages.stern.nyu.edu/~adamodar (the stable HTML tables,
    not the dated Excel files, so no filename-guessing across updates).
  - India CPI inflation (YoY) and GDP growth (YoY): FRED (St. Louis Fed),
    which needs a free API key (FRED_API_KEY).
  - Market news: RSS feeds (Economic Times, Moneycontrol, Livemint,
    Business Standard) — no key.
"""

import datetime
import json
import os
import re
import sys
import time
import traceback
from io import BytesIO
from pathlib import Path

import feedparser
import pandas as pd
import requests
from bs4 import BeautifulSoup

OUT_JSON = Path(__file__).resolve().parent.parent / "docs" / "data" / "markets-data.json"
OUT_JS = Path(__file__).resolve().parent.parent / "docs" / "data" / "markets-data.js"

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36")
SESSION = requests.Session()
SESSION.headers.update({"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9"})


def now_utc():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def http_get(url, retries=3, timeout=20, **kw):
    last_exc = None
    for attempt in range(retries):
        try:
            r = SESSION.get(url, timeout=timeout, **kw)
            r.raise_for_status()
            return r
        except Exception as exc:  # network hiccup, 403, timeout...
            last_exc = exc
            time.sleep(1.2 * (attempt + 1))
    raise last_exc


# ---------------------------------------------------------------------------
# Yahoo Finance quote helper — the public chart API, called directly.
# ---------------------------------------------------------------------------

YAHOO_CHART_HOSTS = ["query1.finance.yahoo.com", "query2.finance.yahoo.com"]


def yahoo_quote(ticker):
    """One ticker's last price, previous close, day range and 52-week range
    straight from Yahoo's public chart JSON endpoint (no auth needed)."""
    last_exc = None
    for host in YAHOO_CHART_HOSTS:
        try:
            url = f"https://{host}/v8/finance/chart/{ticker}"
            r = http_get(url, params={"range": "5d", "interval": "1d"}, retries=2, timeout=15)
            payload = r.json()
            result = (payload.get("chart") or {}).get("result")
            if not result:
                err = (payload.get("chart") or {}).get("error")
                raise RuntimeError(err or "empty chart result")
            meta = result[0]["meta"]
            last = meta.get("regularMarketPrice")
            prev = meta.get("chartPreviousClose")
            if prev is None:
                prev = meta.get("previousClose")
            if last is None or prev is None:
                raise RuntimeError("missing price fields in chart meta")
            chg = float(last) - float(prev)
            chg_pct = (chg / prev) if prev else None
            return {
                "last": round(float(last), 4), "prev_close": round(float(prev), 4),
                "chg": round(chg, 4), "chg_pct": round(chg_pct, 6) if chg_pct is not None else None,
                "day_high": round(meta["regularMarketDayHigh"], 4) if meta.get("regularMarketDayHigh") else None,
                "day_low": round(meta["regularMarketDayLow"], 4) if meta.get("regularMarketDayLow") else None,
                "yr_high": round(meta["fiftyTwoWeekHigh"], 4) if meta.get("fiftyTwoWeekHigh") else None,
                "yr_low": round(meta["fiftyTwoWeekLow"], 4) if meta.get("fiftyTwoWeekLow") else None,
                "name_hint": meta.get("longName") or meta.get("shortName"),
            }
        except Exception as exc:
            last_exc = exc
            continue
    raise last_exc


def fetch_group(tickers_map):
    """tickers_map: {key: (yahoo_ticker, display_name)}. Returns
    {key: {...quote, name}} skipping any ticker that fails, plus a list of
    keys that failed (so the caller can decide stale vs partial)."""
    out, failed = {}, []
    for key, (ticker, name) in tickers_map.items():
        try:
            q = yahoo_quote(ticker)
            q["name"] = name
            q["ticker"] = ticker
            out[key] = q
        except Exception as exc:
            failed.append(key)
            print(f"  ~ {key} ({ticker}) failed: {exc}", file=sys.stderr)
        time.sleep(0.2)
    return out, failed


# ---------------------------------------------------------------------------
# Indices (Nifty 50, Sensex, Bank Nifty, sector indices, India VIX)
# ---------------------------------------------------------------------------

CORE_INDICES = {
    "NIFTY50": ("^NSEI", "Nifty 50"),
    "SENSEX": ("^BSESN", "BSE Sensex"),
    "BANKNIFTY": ("^NSEBANK", "Nifty Bank"),
    "INDIAVIX": ("^INDIAVIX", "India VIX"),
}

SECTOR_INDICES = {
    "NIFTY_IT": ("^CNXIT", "Nifty IT"),
    "NIFTY_AUTO": ("^CNXAUTO", "Nifty Auto"),
    "NIFTY_FMCG": ("^CNXFMCG", "Nifty FMCG"),
    "NIFTY_PHARMA": ("^CNXPHARMA", "Nifty Pharma"),
    "NIFTY_METAL": ("^CNXMETAL", "Nifty Metal"),
    "NIFTY_REALTY": ("^CNXREALTY", "Nifty Realty"),
    "NIFTY_ENERGY": ("^CNXENERGY", "Nifty Energy"),
    "NIFTY_PSU_BANK": ("^CNXPSUBANK", "Nifty PSU Bank"),
    "NIFTY_MEDIA": ("^CNXMEDIA", "Nifty Media"),
    "NIFTY_FIN_SERVICE": ("^CNXFIN", "Nifty Financial Services"),
    "NIFTY_INFRA": ("^CNXINFRA", "Nifty Infrastructure"),
    "NIFTY_MIDCAP50": ("^NSEMDCP50", "Nifty Midcap 50"),
}


def fetch_indices():
    core, core_failed = fetch_group(CORE_INDICES)
    sectors, sector_failed = fetch_group(SECTOR_INDICES)
    if not core:
        raise RuntimeError("no core indices resolved")
    return {
        "core": core, "sectors": sectors,
        "source": "Yahoo Finance (NSE/BSE indices)",
        "as_of": now_utc(),
        "partial": bool(core_failed or sector_failed),
    }


# ---------------------------------------------------------------------------
# FX, commodities, global
# ---------------------------------------------------------------------------

FX_TICKERS = {
    "USDINR": ("USDINR=X", "USD / INR"),
    "EURINR": ("EURINR=X", "EUR / INR"),
    "GBPINR": ("GBPINR=X", "GBP / INR"),
    "JPYINR": ("JPYINR=X", "JPY / INR"),
}

COMMODITY_TICKERS = {
    "GOLD": ("GC=F", "Gold (COMEX, USD/oz)"),
    "SILVER": ("SI=F", "Silver (COMEX, USD/oz)"),
    "CRUDE_WTI": ("CL=F", "Crude Oil WTI (NYMEX, USD/bbl)"),
    "CRUDE_BRENT": ("BZ=F", "Crude Oil Brent (ICE, USD/bbl)"),
}

GLOBAL_INDEX_TICKERS = {
    "SPX": ("^GSPC", "S&P 500"),
    "DJI": ("^DJI", "Dow Jones Industrial Average"),
    "NASDAQ": ("^IXIC", "Nasdaq Composite"),
    "FTSE100": ("^FTSE", "FTSE 100"),
    "DAX": ("^GDAXI", "DAX"),
    "CAC40": ("^FCHI", "CAC 40"),
    "NIKKEI225": ("^N225", "Nikkei 225"),
    "HANGSENG": ("^HSI", "Hang Seng"),
    "SHANGHAI": ("000001.SS", "Shanghai Composite"),
}


def fetch_fx():
    fx, failed = fetch_group(FX_TICKERS)
    if not fx:
        raise RuntimeError("no FX rates resolved")
    return {"rates": fx, "source": "Yahoo Finance", "as_of": now_utc(), "partial": bool(failed)}


def fetch_commodities():
    com, failed = fetch_group(COMMODITY_TICKERS)
    if not com:
        raise RuntimeError("no commodities resolved")
    usdinr = None
    try:
        usdinr = yahoo_quote("USDINR=X")["last"]
    except Exception:
        pass
    inr_est = {}
    if usdinr:
        if "GOLD" in com:
            inr_est["gold_inr_per_10g"] = round(com["GOLD"]["last"] * usdinr * 10 / 31.1034768, 0)
        if "SILVER" in com:
            inr_est["silver_inr_per_kg"] = round(com["SILVER"]["last"] * usdinr * 1000 / 31.1034768, 0)
    return {
        "items": com, "inr_estimate": inr_est,
        "inr_estimate_note": "Indicative only: COMEX/NYMEX USD spot converted at the current USDINR rate. Not the MCX settlement price or Indian retail price, which include duties, GST and local premiums.",
        "source": "Yahoo Finance", "as_of": now_utc(), "partial": bool(failed),
    }


def fetch_global():
    idx, failed = fetch_group(GLOBAL_INDEX_TICKERS)
    us10y = None
    try:
        # Yahoo's chart API meta already reports ^TNX in percent (e.g. 4.839 = 4.839%),
        # not the old ×10 quoting convention some other feeds use.
        us10y = yahoo_quote("^TNX")
    except Exception as exc:
        print(f"  ~ US 10Y failed: {exc}", file=sys.stderr)
    if not idx and us10y is None:
        raise RuntimeError("no global data resolved")
    return {
        "indices": idx, "us_10y": us10y,
        "source": "Yahoo Finance", "as_of": now_utc(), "partial": bool(failed or us10y is None),
    }


# ---------------------------------------------------------------------------
# Stock universe (Nifty 50 + Nifty Next 50) — quotes, search, movers
# ---------------------------------------------------------------------------

NIFTY_CSV_URLS = {
    "NIFTY 50": "https://archives.nseindia.com/content/indices/ind_nifty50list.csv",
    "NIFTY NEXT 50": "https://archives.nseindia.com/content/indices/ind_niftynext50list.csv",
}

# Used only if NSE's own CSVs can't be fetched (keeps the tab populated).
FALLBACK_SYMBOLS = [
    "RELIANCE", "TCS", "HDFCBANK", "ICICIBANK", "INFY", "BHARTIARTL", "ITC", "LT",
    "SBIN", "HINDUNILVR", "BAJFINANCE", "HCLTECH", "MARUTI", "SUNPHARMA", "KOTAKBANK",
    "AXISBANK", "TITAN", "ULTRACEMCO", "ASIANPAINT", "NESTLEIND", "BAJAJFINSV", "WIPRO",
    "ADANIENT", "ADANIPORTS", "NTPC", "POWERGRID", "M&M", "TATAMOTORS", "TATASTEEL",
    "JSWSTEEL", "COALINDIA", "ONGC", "HINDALCO", "DRREDDY", "CIPLA", "GRASIM", "TECHM",
    "BRITANNIA", "EICHERMOT", "BPCL", "DIVISLAB", "APOLLOHOSP", "HEROMOTOCO", "INDUSINDBK",
    "SBILIFE", "HDFCLIFE", "BAJAJ-AUTO", "SHRIRAMFIN", "TATACONSUM", "LTIM",
]


def fetch_nse_symbol_universe():
    """Current Nifty 50 + Nifty Next 50 constituents from NSE's own published
    CSVs (archives.nseindia.com — static files, not the bot-protected live
    API). Falls back to a hardcoded Nifty-50-ish list if that fails."""
    symbols = {}
    for index_name, url in NIFTY_CSV_URLS.items():
        try:
            r = http_get(url, headers={"Referer": "https://www.nseindia.com/"})
            df = pd.read_csv(BytesIO(r.content))
            for _, row in df.iterrows():
                sym = str(row.get("Symbol", "")).strip()
                if sym:
                    symbols[sym] = {
                        "name": str(row.get("Company Name", sym)).strip(),
                        "sector": str(row.get("Industry", "")).strip(),
                        "index": index_name,
                    }
        except Exception as exc:
            print(f"  ~ NSE constituent list for {index_name} failed: {exc}", file=sys.stderr)
    if symbols:
        return symbols, "NSE (ind_nifty50list.csv / ind_niftynext50list.csv)"
    return ({s: {"name": s, "sector": "", "index": "NIFTY 50"} for s in FALLBACK_SYMBOLS},
            "hardcoded fallback list (NSE CSV unreachable this run)")


def fetch_stock_universe():
    meta, source = fetch_nse_symbol_universe()
    rows, failed = [], []
    for sym, info in meta.items():
        ticker = f"{sym}.NS"
        try:
            q = yahoo_quote(ticker)
        except Exception as exc:
            failed.append(sym)
            print(f"  ~ stock {ticker} failed: {exc}", file=sys.stderr)
            continue
        rows.append({
            "symbol": sym, "name": info["name"], "sector": info["sector"], "index": info["index"],
            "last": q["last"], "prev_close": q["prev_close"], "chg": q["chg"], "chg_pct": q["chg_pct"],
            "day_high": q["day_high"], "day_low": q["day_low"],
            "yr_high": q["yr_high"], "yr_low": q["yr_low"],
        })
        time.sleep(0.15)
    if not rows:
        raise RuntimeError("no stock quotes resolved")
    ranked = sorted([r for r in rows if r["chg_pct"] is not None], key=lambda r: r["chg_pct"])
    gainers = list(reversed(ranked[-5:])) if ranked else []
    losers = ranked[:5] if ranked else []
    return {
        "universe": sorted(rows, key=lambda r: r["symbol"]),
        "movers": {"gainers": gainers, "losers": losers},
        "source": f"Yahoo Finance, universe from {source}",
        "as_of": now_utc(),
        "partial": bool(failed),
        "failed_count": len(failed),
    }


# ---------------------------------------------------------------------------
# RBI — policy rates, reserve ratios, T-bill / G-sec yields, reference FX
# ---------------------------------------------------------------------------

RBI_NSDP_URL = "https://www.rbi.org.in/Scripts/BS_NSDPDisplay.aspx?param=4"

RBI_ROW_MAP = {
    "repo_rate": "Policy Repo Rate",
    "fixed_reverse_repo_rate": "Fixed Reverse Repo Rate",
    "sdf_rate": "Standing Deposit Facility (SDF) Rate",
    "msf_rate": "Marginal Standing Facility (MSF) Rate",
    "bank_rate": "Bank Rate",
    "crr": "Cash Reserve Ratio",
    "slr": "Statutory Liquidity Ratio",
    "tbill_91d": "91-Day Treasury Bill (Primary) Yield",
    "tbill_182d": "182-Day Treasury Bill (Primary) Yield",
    "tbill_364d": "364-Day Treasury Bill (Primary) Yield",
    "gsec_10y_fbil": "10-Year G-Sec Par Yield (FBIL)",
    "usdinr_fbil_ref": "INR-US$ Spot Rate",
    "eurinr_fbil_ref": "INR-Euro Spot Rate",
}


def _parse_float(text):
    text = (text or "").strip().replace(",", "")
    m = re.search(r"-?\d+\.?\d*", text)
    return float(m.group()) if m else None


def fetch_rbi_rates():
    r = http_get(RBI_NSDP_URL)
    soup = BeautifulSoup(r.content, "lxml")

    date_match = re.search(r"Date\s*:\s*([A-Za-z]+ \d{1,2},\s*\d{4})", soup.get_text())
    as_of = date_match.group(1) if date_match else None

    values = {}
    for tr in soup.find_all("tr"):
        cells = tr.find_all("td")
        if len(cells) < 2:
            continue
        label = cells[0].get_text(strip=True)
        for key, needle in RBI_ROW_MAP.items():
            if key in values:
                continue
            if label.startswith(needle):
                last_val = _parse_float(cells[-1].get_text())
                if last_val is not None:
                    values[key] = last_val

    if "repo_rate" not in values:
        raise RuntimeError("could not locate Policy Repo Rate row on RBI NSDP page")

    # A compact "curve" for the G-sec tab: T-bill yields + the FBIL 10Y par
    # yield, all from the same authoritative RBI table (no scraping of a
    # JS-rendered bond-yield site, which could not be done reliably).
    curve = []
    for tenor, key in (("91D", "tbill_91d"), ("182D", "tbill_182d"), ("364D", "tbill_364d"), ("10Y", "gsec_10y_fbil")):
        if key in values:
            curve.append({"tenor": tenor, "yield": values[key]})

    return {
        "rates": values, "curve": curve,
        "source": "RBI National Summary Data Page (official IMF SDDS/NSDP page)",
        "source_url": RBI_NSDP_URL,
        "as_of": as_of or now_utc(),
        "note": "Published weekly/fortnightly by RBI, not real-time. SDF = Standing Deposit Facility (floor of the LAF corridor); MSF = Marginal Standing Facility (ceiling). The G-sec curve here is T-bill yields plus FBIL's official 10Y par yield — RBI's own table, not a full multi-maturity bond curve.",
    }


# ---------------------------------------------------------------------------
# Damodaran — India ERP / CRP, US implied ERP (NYU Stern)
# ---------------------------------------------------------------------------

CTRYPREM_URL = "https://pages.stern.nyu.edu/~adamodar/New_Home_Page/datafile/ctryprem.html"
HISTIMPL_URL = "https://pages.stern.nyu.edu/~adamodar/New_Home_Page/datafile/histimpl.html"


def _norm_ws(s):
    return re.sub(r"\s+", " ", s or "").strip()


def fetch_damodaran():
    r1 = http_get(CTRYPREM_URL)
    soup = BeautifulSoup(r1.content, "lxml")

    header_row = None
    for tr in soup.find_all("tr"):
        cells = [c.get_text(strip=True) for c in tr.find_all("td")]
        if cells[:1] == ["Country"]:
            header_row = [_norm_ws(c) for c in cells]
            break
    if header_row is None:
        raise RuntimeError("could not find the country-risk-premium header row")
    col = {name: i for i, name in enumerate(header_row)}

    india_row = None
    for tr in soup.find_all("tr"):
        cells = [c.get_text(strip=True) for c in tr.find_all("td")]
        if cells[:1] == ["India"]:
            india_row = cells
            break
    if india_row is None:
        raise RuntimeError("could not find India's row in the country-risk-premium table")

    def col_val(name_substr):
        for name, i in col.items():
            if name_substr.lower() in name.lower() and i < len(india_row):
                return _parse_float(india_row[i])
        return None

    india_crp = col_val("Country Risk")
    india_erp = col_val("Equity Risk")
    # Position-based fallback: Country, Rating, Default Spread, CRP, ERP, Tax...
    if india_crp is None and len(india_row) > 3:
        india_crp = _parse_float(india_row[3])
    if india_erp is None and len(india_row) > 4:
        india_erp = _parse_float(india_row[4])
    india_rating = india_row[1] if len(india_row) > 1 else None

    m = re.search(r"last full update:\s*([A-Za-z]+ \d{1,2},\s*\d{4})", soup.get_text(), re.I)
    crp_as_of = m.group(1) if m else None

    r2 = http_get(HISTIMPL_URL)
    soup2 = BeautifulSoup(r2.content, "lxml")
    last_data_row, last_year = None, None
    for tr in soup2.find_all("tr"):
        cells = [c.get_text(strip=True) for c in tr.find_all("td")]
        if cells and re.fullmatch(r"(19|20)\d{2}", cells[0] or ""):
            last_data_row, last_year = cells, cells[0]
    us_implied_erp = _parse_float(last_data_row[-1]) if last_data_row else None

    if india_erp is None or us_implied_erp is None:
        raise RuntimeError("could not parse both India ERP and US implied ERP")

    return {
        "india_total_erp": india_erp, "india_country_risk_premium": india_crp,
        "india_rating": india_rating,
        "us_implied_erp": us_implied_erp, "us_implied_erp_year": last_year,
        "source": "Aswath Damodaran, NYU Stern (pages.stern.nyu.edu/~adamodar)",
        "source_urls": [CTRYPREM_URL, HISTIMPL_URL],
        "as_of": f"country premiums: {crp_as_of or 'see source'}; US implied ERP: {last_year or 'see source'} (annual)",
        "note": "Total ERP for a country = mature-market (US) implied ERP + that country's own risk premium. India's own country risk premium is quoted separately.",
    }


# ---------------------------------------------------------------------------
# Macro — India CPI inflation & GDP growth via FRED
# ---------------------------------------------------------------------------

FRED_SERIES = {
    "india_cpi_yoy": ("CPALTT01INM659N", "India CPI inflation, YoY (monthly)"),
    "india_gdp_yoy": ("INDGDPRQPSMEI", "India real GDP growth, YoY (quarterly)"),
}


def fetch_fred_series(series_id, api_key):
    url = "https://api.stlouisfed.org/fred/series/observations"
    params = {
        "series_id": series_id, "api_key": api_key, "file_type": "json",
        "sort_order": "desc", "limit": 6,
    }
    r = http_get(url, params=params)
    obs = r.json().get("observations", [])
    for o in obs:  # most recent non-missing value
        if o.get("value") not in (None, ".", ""):
            return float(o["value"]), o["date"]
    raise RuntimeError(f"no usable observation for {series_id}")


def fetch_macro():
    api_key = os.environ.get("FRED_API_KEY")
    if not api_key:
        raise RuntimeError("FRED_API_KEY not set - skipping CPI/GDP (see README for setup)")
    out = {}
    for key, (series_id, label) in FRED_SERIES.items():
        value, date = fetch_fred_series(series_id, api_key)
        out[key] = {"value": round(value, 2), "period": date, "label": label, "series_id": series_id}
    if not out:
        raise RuntimeError("no FRED series resolved")
    return {"series": out, "source": "FRED, Federal Reserve Bank of St. Louis", "as_of": now_utc()}


# ---------------------------------------------------------------------------
# News (RSS — no key)
# ---------------------------------------------------------------------------

NEWS_FEEDS = {
    "Economic Times Markets": "https://economictimes.indiatimes.com/markets/rssfeeds/1977021501.cms",
    "Moneycontrol Markets": "https://www.moneycontrol.com/rss/marketreports.xml",
    "Livemint Markets": "https://www.livemint.com/rss/markets",
    "Business Standard Markets": "https://www.business-standard.com/rss/markets-106.rss",
}


def fetch_news():
    items, failed = [], []
    for source, url in NEWS_FEEDS.items():
        try:
            r = http_get(url, timeout=15)
            feed = feedparser.parse(r.content)
            for e in feed.entries[:12]:
                items.append({
                    "title": e.get("title", "").strip(),
                    "link": e.get("link"),
                    "source": source,
                    "published": e.get("published", e.get("updated", "")),
                })
        except Exception as exc:
            failed.append(source)
            print(f"  ~ news feed {source} failed: {exc}", file=sys.stderr)

    def parse_dt(item):
        pub = item.get("published")
        if not pub:
            return pd.NaT
        try:
            return pd.to_datetime(pub, utc=True, errors="coerce")
        except Exception:
            return pd.NaT

    seen, deduped = set(), []
    for it in items:
        key = it["link"] or it["title"]
        if key in seen:
            continue
        seen.add(key)
        it["_dt"] = parse_dt(it)
        deduped.append(it)
    deduped.sort(key=lambda it: (it["_dt"] is pd.NaT, it["_dt"]), reverse=True)
    for it in deduped:
        del it["_dt"]
    if not deduped:
        raise RuntimeError("no news items parsed from any feed")
    return {
        "items": deduped[:30],
        "source": ", ".join(NEWS_FEEDS.keys()),
        "as_of": now_utc(), "partial": bool(failed),
    }


# ---------------------------------------------------------------------------
# Orchestration
# ---------------------------------------------------------------------------

BLOCKS = [
    ("indices", fetch_indices),
    ("fx", fetch_fx),
    ("commodities", fetch_commodities),
    ("global", fetch_global),
    ("stocks", fetch_stock_universe),
    ("rbi", fetch_rbi_rates),
    ("damodaran", fetch_damodaran),
    ("macro", fetch_macro),
    ("news", fetch_news),
]


def load_previous():
    if OUT_JSON.exists():
        try:
            return json.loads(OUT_JSON.read_text(encoding="utf-8"))
        except Exception:
            return {}
    return {}


def main():
    prev = load_previous()
    result = {"schema_version": 1, "meta": {"generated_utc": now_utc(), "pipeline": "pipeline/markets.py"}}
    block_status = {}

    for name, fn in BLOCKS:
        try:
            data = fn()
            data["status"] = "ok"
            result[name] = data
            block_status[name] = "ok"
            print(f"OK      {name}", flush=True)
        except Exception as exc:
            print(f"FAILED  {name}: {exc}", file=sys.stderr, flush=True)
            traceback.print_exc(file=sys.stderr)
            if name in prev and isinstance(prev[name], dict):
                stale = dict(prev[name])
                stale["status"] = "stale"
                stale["stale_since"] = prev.get("meta", {}).get("generated_utc")
                stale["last_error"] = str(exc)
                result[name] = stale
                block_status[name] = "stale"
            else:
                result[name] = {"status": "error", "last_error": str(exc)}
                block_status[name] = "error"

    result["meta"]["block_status"] = block_status

    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(json.dumps(result, separators=(",", ":"), ensure_ascii=False), encoding="utf-8")
    OUT_JS.write_text(
        "/* Generated by pipeline/markets.py — do not edit by hand. */\n"
        "window.MARKETS_DATA = " + json.dumps(result, separators=(",", ":"), ensure_ascii=False) + ";",
        encoding="utf-8",
    )

    ok_count = sum(1 for v in block_status.values() if v == "ok")
    print(f"\n{ok_count}/{len(BLOCKS)} blocks fetched fresh this run.", flush=True)
    if ok_count == 0:
        print("No block fetched fresh at all — failing the run.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
