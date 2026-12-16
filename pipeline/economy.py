"""
economy.py — India vs. 13 other economies: GDP growth, CPI inflation,
unemployment and central-bank policy rates, each with ~20 years of
history. Writes docs/data/economy-data.json / .js. Standalone pipeline,
same stale-fallback design as markets.py / sectors.py (pipeline/common.py).

Sources (fallback hierarchy, cheapest/most-direct first):
  - Policy rates: FRED's OECD-sourced short-term interbank/call-money rate
    series (IRSTCI01<country>M156N) — the one FRED series family with
    reasonably current coverage across all 14 countries tracked here
    (needs FRED_API_KEY; India's actual RBI repo rate is already shown
    elsewhere, on the Markets tab — this uses the same proxy series as
    every other country so the comparison stays apples-to-apples).
  - GDP growth, CPI inflation, unemployment: the World Bank's own REST API
    (api.worldbank.org) first — free, keyless, one call per country per
    indicator, ~20 years of annual history. Where a country has no World
    Bank observation for an indicator, falls back to the IMF's DataMapper
    API (also free, keyless, World Economic Outlook database) for that
    country only.
"""

import json
import os
import sys
import time
from pathlib import Path

from common import http_get, new_session, now_utc, run_pipeline

OUT_JSON = Path(__file__).resolve().parent.parent / "docs" / "data" / "economy-data.json"
OUT_JS = Path(__file__).resolve().parent.parent / "docs" / "data" / "economy-data.js"

SESSION = new_session()
CURRENT_YEAR = 2026  # bounds history windows; harmless if it drifts a year behind real time

COUNTRIES = {
    "IN": {"name": "India", "flag": "\U0001F1EE\U0001F1F3", "iso3": "IND", "fred_cc": "IN"},
    "US": {"name": "United States", "flag": "\U0001F1FA\U0001F1F8", "iso3": "USA", "fred_cc": "US"},
    "CN": {"name": "China", "flag": "\U0001F1E8\U0001F1F3", "iso3": "CHN", "fred_cc": "CN"},
    "JP": {"name": "Japan", "flag": "\U0001F1EF\U0001F1F5", "iso3": "JPN", "fred_cc": "JP"},
    "DE": {"name": "Germany", "flag": "\U0001F1E9\U0001F1EA", "iso3": "DEU", "fred_cc": "DE"},
    "GB": {"name": "United Kingdom", "flag": "\U0001F1EC\U0001F1E7", "iso3": "GBR", "fred_cc": "GB"},
    "FR": {"name": "France", "flag": "\U0001F1EB\U0001F1F7", "iso3": "FRA", "fred_cc": "FR"},
    "BR": {"name": "Brazil", "flag": "\U0001F1E7\U0001F1F7", "iso3": "BRA", "fred_cc": "BR"},
    "ZA": {"name": "South Africa", "flag": "\U0001F1FF\U0001F1E6", "iso3": "ZAF", "fred_cc": "ZA"},
    "ID": {"name": "Indonesia", "flag": "\U0001F1EE\U0001F1E9", "iso3": "IDN", "fred_cc": "ID"},
    "KR": {"name": "South Korea", "flag": "\U0001F1F0\U0001F1F7", "iso3": "KOR", "fred_cc": "KR"},
    "AU": {"name": "Australia", "flag": "\U0001F1E6\U0001F1FA", "iso3": "AUS", "fred_cc": "AU"},
    "CA": {"name": "Canada", "flag": "\U0001F1E8\U0001F1E6", "iso3": "CAN", "fred_cc": "CA"},
    "MX": {"name": "Mexico", "flag": "\U0001F1F2\U0001F1FD", "iso3": "MEX", "fred_cc": "MX"},
}

HISTORY_YEARS = 20


# ---------------------------------------------------------------------------
# World Bank — annual history, one country/indicator per call (fast & free)
# ---------------------------------------------------------------------------

def wb_series(iso2, indicator_code):
    url = f"https://api.worldbank.org/v2/country/{iso2}/indicator/{indicator_code}"
    r = http_get(SESSION, url, params={"format": "json", "per_page": 150, "date": f"{CURRENT_YEAR - HISTORY_YEARS}:{CURRENT_YEAR}"}, timeout=30)
    data = r.json()
    if not isinstance(data, list) or len(data) < 2 or not data[1]:
        return []
    rows = [(rec["date"], rec["value"]) for rec in data[1] if rec.get("value") is not None]
    rows.sort(key=lambda t: t[0])
    return rows


# ---------------------------------------------------------------------------
# IMF DataMapper — one call returns every country; used only to fill a gap
# ---------------------------------------------------------------------------

_imf_cache = {}


def imf_all_countries(indicator_code):
    if indicator_code in _imf_cache:
        return _imf_cache[indicator_code]
    url = f"https://www.imf.org/external/datamapper/api/v1/{indicator_code}"
    r = http_get(SESSION, url, timeout=30)
    vals = r.json().get("values", {}).get(indicator_code, {})
    _imf_cache[indicator_code] = vals
    return vals


def imf_series(iso3, indicator_code):
    vals = imf_all_countries(indicator_code).get(iso3, {})
    rows = [(y, v) for y, v in vals.items() if v is not None and y.isdigit() and int(y) <= CURRENT_YEAR
            and int(y) >= CURRENT_YEAR - HISTORY_YEARS]
    rows.sort(key=lambda t: t[0])
    return rows


def fetch_wb_then_imf_indicator(wb_code, imf_code, label, unit):
    by_country, failed = {}, []
    for cc, meta in COUNTRIES.items():
        try:
            rows = wb_series(cc, wb_code)
            source = "World Bank"
            if not rows:
                rows = imf_series(meta["iso3"], imf_code)
                source = "IMF World Economic Outlook (DataMapper)"
            if not rows:
                failed.append(cc)
                continue
            history = [{"period": y, "value": round(v, 3)} for y, v in rows]
            latest = history[-1]
            by_country[cc] = {"history": history, "latest": {"value": latest["value"], "period": latest["period"]}, "source": source}
        except Exception as exc:
            failed.append(cc)
            print(f"  ~ {label} for {cc} failed: {exc}", file=sys.stderr)
        time.sleep(0.15)
    if not by_country:
        raise RuntimeError(f"no countries resolved for {label}")
    return {
        "label": label, "unit": unit, "by_country": by_country,
        "source": "World Bank (primary), IMF World Economic Outlook (fallback where World Bank has no observation)",
        "as_of": now_utc(), "partial": bool(failed), "failed": failed,
    }


def fetch_gdp_growth():
    return fetch_wb_then_imf_indicator("NY.GDP.MKTP.KD.ZG", "NGDP_RPCH", "Real GDP growth, annual", "%")


def fetch_cpi_inflation():
    return fetch_wb_then_imf_indicator("FP.CPI.TOTL.ZG", "PCPIPCH", "CPI inflation, annual average", "%")


def fetch_unemployment():
    return fetch_wb_then_imf_indicator("SL.UEM.TOTL.ZS", "LUR", "Unemployment rate, annual", "%")


# ---------------------------------------------------------------------------
# FRED — central-bank policy-rate proxy, monthly, ~20y history
# ---------------------------------------------------------------------------

def fetch_fred_observations(series_id, api_key, limit=260):
    url = "https://api.stlouisfed.org/fred/series/observations"
    r = http_get(SESSION, url, params={
        "series_id": series_id, "api_key": api_key, "file_type": "json",
        "sort_order": "desc", "limit": limit,
    }, timeout=20)
    obs = r.json().get("observations", [])
    rows = [(o["date"], float(o["value"])) for o in obs if o.get("value") not in (None, ".", "")]
    rows.sort(key=lambda t: t[0])
    cutoff = f"{CURRENT_YEAR - HISTORY_YEARS}-01-01"
    return [r for r in rows if r[0] >= cutoff]


def fetch_policy_rate():
    api_key = os.environ.get("FRED_API_KEY")
    if not api_key:
        raise RuntimeError("FRED_API_KEY not set - skipping policy rates (see README for setup)")
    by_country, failed = {}, []
    for cc, meta in COUNTRIES.items():
        series_id = f"IRSTCI01{meta['fred_cc']}M156N"
        try:
            rows = fetch_fred_observations(series_id, api_key)
            if not rows:
                failed.append(cc)
                continue
            history = [{"period": d, "value": round(v, 3)} for d, v in rows]
            latest = history[-1]
            by_country[cc] = {"history": history, "latest": {"value": latest["value"], "period": latest["period"]}, "series_id": series_id}
        except Exception as exc:
            failed.append(cc)
            print(f"  ~ policy rate for {cc} failed: {exc}", file=sys.stderr)
        time.sleep(0.15)
    if not by_country:
        raise RuntimeError("no policy rates resolved")
    return {
        "label": "Central-bank policy rate (OECD short-term interbank/call-money proxy)", "unit": "%",
        "by_country": by_country,
        "source": "FRED (St. Louis Fed), OECD Main Economic Indicators series IRSTCI01",
        "as_of": now_utc(), "partial": bool(failed), "failed": failed,
        "note": "A consistent cross-country proxy, not always each central bank's own headline rate. India's actual "
                "RBI repo rate is shown on the Markets tab; this series is used here so all 14 countries are "
                "measured the same way.",
    }


# ---------------------------------------------------------------------------
# Orchestration
# ---------------------------------------------------------------------------

BLOCKS = [
    ("gdp_growth", fetch_gdp_growth),
    ("cpi_inflation", fetch_cpi_inflation),
    ("unemployment", fetch_unemployment),
    ("policy_rate", fetch_policy_rate),
]


def main():
    rc = run_pipeline(BLOCKS, OUT_JSON, OUT_JS, "ECONOMY_DATA", "pipeline/economy.py")
    # countries metadata is static — stitch it in after the fact so it's
    # always present even if every data block somehow failed.
    try:
        data = json.loads(OUT_JSON.read_text(encoding="utf-8"))
        data["countries"] = COUNTRIES
        OUT_JSON.write_text(json.dumps(data, separators=(",", ":"), ensure_ascii=False), encoding="utf-8")
        OUT_JS.write_text(
            "/* Generated by pipeline/economy.py — do not edit by hand. */\n"
            "window.ECONOMY_DATA = " + json.dumps(data, separators=(",", ":"), ensure_ascii=False) + ";",
            encoding="utf-8",
        )
    except Exception as exc:
        print(f"  ~ could not stitch countries metadata: {exc}", file=sys.stderr)
    return rc


if __name__ == "__main__":
    sys.exit(main())
