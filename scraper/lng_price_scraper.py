#!/usr/bin/env python3
"""
Grafainance LNG Price Scraper (JKM + TTF)

Fetches daily JKM (Asia) and TTF (Europe) natural gas benchmark prices
from lngpriceindex.com and pushes them to InfluxDB.

The source site is a static SPA that embeds daily benchmark data in its
main JavaScript bundle.  We:
  1. Download the homepage HTML.
  2. Locate the hashed main JS bundle URL.
  3. Download the bundle and parse the embedded 7-day chart data.
  4. Write one InfluxDB point per benchmark per day.

Prices are stored in USD/MMBtu (JKM is native; TTF is the site's own
USD/MMBtu equivalent of the €/MWh front-month).

Measurements written
--------------------
  jkm_price   field: price  (USD/MMBtu)
  ttf_price   field: price  (USD/MMBtu)

Designed to run every 4 hours alongside the other scrapers.

Usage:
    python lng_price_scraper.py

Environment Variables:
    INFLUX_URL      - InfluxDB URL (default: http://localhost:8086)
    INFLUX_TOKEN    - InfluxDB authentication token
    INFLUX_ORG      - InfluxDB organization (default: grafainance)
    INFLUX_BUCKET   - InfluxDB bucket (default: market_sentiment)
"""

import re
import json
from datetime import datetime, timezone
from typing import Dict, List, Tuple

from influxdb_client import Point

import common

logger = common.get_logger("lng")

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------
SITE_URL = "https://lngpriceindex.com/"
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
}

# Regex to find the hashed main bundle in the HTML
# e.g. src="/assets/index-CQA6stea.js"
BUNDLE_RE = re.compile(r'src="(/assets/index-[A-Za-z0-9_-]+\.js)"')

# Regex to extract the 7-day chart data object from the JS bundle.
# The variable contains {"7D":[...],"30D":[...],...}
# We look for the pattern: ={"7D":[ ... ]}; and extract the full object.
CHART_DATA_RE = re.compile(
    r'=(\{"7D":\[.*?\],"30D":\[.*?\],"90D":\[.*?\],"1Y":\[.*?\]\})'
)

# Regex to extract the hardcoded "today" settlement prices from the JS bundle.
# The chart arrays lag this snapshot by weeks (upstream build cadence),
# so we also pull the snapshot to get a fresh same-day datapoint.
# Example match in bundle:
#   key:"jkm",label:"JKM",price:"$17.02",change:"+0.21%",...
SNAPSHOT_PRICE_RE = re.compile(
    r'key:"(jkm|ttf)"[^}]*?price:"\$([0-9]+(?:\.[0-9]+)?)"'
)

# Month abbreviation → number
MONTH_MAP = {
    "Jan": 1, "Feb": 2, "Mar": 3, "Apr": 4,
    "May": 5, "Jun": 6, "Jul": 7, "Aug": 8,
    "Sep": 9, "Oct": 10, "Nov": 11, "Dec": 12,
}

# ---------------------------------------------------------------------------
# Data fetching
# ---------------------------------------------------------------------------

def fetch_bundle_url() -> str:
    """Fetch the homepage and return the absolute URL of the main JS bundle.

    Raises:
        common.FetchError: homepage unreachable after retries.
        common.ParseError: homepage loaded but the bundle script tag changed.
    """
    resp = common.http_get(SITE_URL, headers=HEADERS, logger=logger)
    match = BUNDLE_RE.search(resp.text)
    if not match:
        raise common.ParseError("Could not find main JS bundle URL in homepage HTML")
    bundle_url = f"https://lngpriceindex.com{match.group(1)}"
    logger.info("Found JS bundle: %s", bundle_url)
    return bundle_url


def fetch_bundle_text(bundle_url: str) -> str:
    """Download the JS bundle and return its text."""
    return common.http_get(bundle_url, headers=HEADERS, logger=logger).text


def extract_chart_entries(js_text: str) -> List[dict]:
    """Extract the 7-day chart data array from the JS bundle text."""
    match = CHART_DATA_RE.search(js_text)
    if not match:
        logger.error("Could not locate chart data object in JS bundle")
        return []

    raw = match.group(1)
    # JS object keys are unquoted identifiers – add quotes to make valid JSON
    json_str = re.sub(r"(?<=[{,])(\w+):", r'"\1":', raw)

    try:
        data = json.loads(json_str)
    except json.JSONDecodeError as exc:
        logger.error("Failed to parse chart data JSON: %s", exc)
        return []

    entries = data.get("7D", [])
    logger.info("Parsed 7D chart data: %d entries", len(entries))
    return entries


def extract_snapshot_prices(js_text: str) -> Dict[str, float]:
    """
    Extract the hardcoded "today" JKM/TTF settlement prices from the bundle.

    Returns a dict like {"JKM": 17.02, "TTF": 15.22}. Missing keys are omitted.
    """
    result: Dict[str, float] = {}
    for key, val in SNAPSHOT_PRICE_RE.findall(js_text):
        try:
            result[key.upper()] = float(val)
        except ValueError:
            logger.warning("Could not parse snapshot price for %s: %r", key, val)
    if result:
        logger.info("Parsed snapshot prices: %s", result)
    else:
        logger.warning("Could not locate snapshot prices in JS bundle")
    return result


# ---------------------------------------------------------------------------
# Date resolution
# ---------------------------------------------------------------------------

def resolve_dates(entries: List[dict]) -> List[Tuple[datetime, dict]]:
    """
    Convert short date labels ("Mar 20") into full UTC datetime objects.

    Uses today's date as the anchor: the most recent entry is assumed to be
    today or very recent.  We walk backwards and handle month/year boundaries.

    Returns list of (datetime_utc, entry) tuples.
    """
    today = datetime.now(timezone.utc).date()
    result: List[Tuple[datetime, dict]] = []

    for entry in reversed(entries):
        label = entry.get("date", "")
        parts = label.split()
        if len(parts) != 2:
            logger.warning("Skipping entry with unexpected date format: %s", label)
            continue
        month_abbr, day_str = parts
        month = MONTH_MAP.get(month_abbr)
        if month is None:
            logger.warning("Unknown month abbreviation: %s", month_abbr)
            continue
        day = int(day_str)

        # Determine year: if the month-day is in the future relative to
        # today, it must belong to the previous year.
        year = today.year
        try:
            candidate = datetime(year, month, day, 12, 0, 0, tzinfo=timezone.utc)
        except ValueError:
            logger.warning("Invalid date: %s %d %d", month_abbr, day, year)
            continue
        if candidate.date() > today:
            year -= 1
            candidate = datetime(year, month, day, 12, 0, 0, tzinfo=timezone.utc)

        result.append((candidate, entry))

    # Return in chronological order
    result.reverse()
    return result


# ---------------------------------------------------------------------------
# InfluxDB points
# ---------------------------------------------------------------------------

def build_points(dated_entries: List[Tuple[datetime, dict]]) -> List[Point]:
    """
    Build InfluxDB Point objects for JKM and TTF from the dated chart entries.

    Timestamps are pinned to 12:00 UTC (same dedup strategy as AECO scraper).
    """
    points: List[Point] = []

    for ts, entry in dated_entries:
        jkm = entry.get("JKM")
        ttf = entry.get("TTF")

        if jkm is not None:
            points.append(
                Point("jkm_price")
                .time(ts)
                .field("price", float(jkm))
            )

        if ttf is not None:
            points.append(
                Point("ttf_price")
                .time(ts)
                .field("price", float(ttf))
            )

    return points


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def scrape() -> int:
    # 1. Discover the JS bundle URL and download it once
    bundle_url = fetch_bundle_url()
    js_text = fetch_bundle_text(bundle_url)

    # 2. Parse the 7-day chart data array (historical context)
    entries = extract_chart_entries(js_text)

    dated = resolve_dates(entries) if entries else []
    if dated:
        logger.info("Resolved %d dated chart entries:", len(dated))
        for ts, e in dated:
            logger.info(
                "  %s  JKM=%s  TTF=%s",
                ts.strftime("%Y-%m-%d"),
                e.get("JKM", "-"),
                e.get("TTF", "-"),
            )
    else:
        logger.warning("No dated chart entries; relying on snapshot only")

    # 3. Parse today's snapshot (more reliable than the chart array, which can
    #    lag the upstream rebuild by weeks). Use today's UTC date at 12:00.
    snapshot = extract_snapshot_prices(js_text)
    if snapshot:
        today_ts = datetime.now(timezone.utc).replace(hour=12, minute=0, second=0, microsecond=0)
        dated.append((today_ts, snapshot))
        logger.info("Added snapshot point %s  JKM=%s  TTF=%s",
                    today_ts.strftime("%Y-%m-%d"),
                    snapshot.get("JKM"), snapshot.get("TTF"))

    if not dated:
        # Both regexes missed: the upstream bundle changed shape.
        raise common.ParseError("No data extracted from chart entries or snapshot")

    # 4. Build InfluxDB points and write them
    points = build_points(dated)
    logger.info("Built %d InfluxDB points (JKM + TTF)", len(points))
    return common.write_points(points, logger=logger)


if __name__ == "__main__":
    common.run("lng", scrape)
