#!/usr/bin/env python3
"""
Grafainance LNG Price Scraper (JKM + TTF)

Fetches daily JKM (Asia) and TTF (Europe) natural gas benchmark prices and
pushes them to InfluxDB.

Data source
-----------
lngpriceindex.com is a static SPA backed by a public Supabase REST table,
`lng_price_assessments`. We query that table directly with the same publishable
anon key the site ships in its own JS bundle.

This replaced an earlier approach that regex-scraped prices out of the hashed
JS bundle. In September 2026 the site moved its prices from build-time literals
to runtime Supabase queries, so the values are no longer in the bundle at all
and every regex missed. Querying the table is both the only thing that still
works and far more stable: it returns typed, dated rows instead of whatever the
bundler happened to emit, and it downloads a few KB instead of 1.2 MB.

If the anon key is ever rotated the request fails with 401, which surfaces as a
fetch_error heartbeat and an alert — a clean, debuggable failure.

Prices are stored in USD/MMBtu.

Measurements written
--------------------
  jkm_price   field: price  (USD/MMBtu)
  ttf_price   field: price  (USD/MMBtu)

Usage:
    python lng_price_scraper.py

Environment Variables:
    LNG_SUPABASE_URL       - Supabase project URL (has a working default)
    LNG_SUPABASE_ANON_KEY  - Publishable anon key (has a working default)
    INFLUX_URL             - InfluxDB URL (default: http://localhost:8086)
    INFLUX_TOKEN           - InfluxDB authentication token
    INFLUX_ORG             - InfluxDB organization (default: grafainance)
    INFLUX_BUCKET          - InfluxDB bucket (default: market_sentiment)
"""

import os
from datetime import datetime, timezone
from typing import Dict, List

from influxdb_client import Point

import common

logger = common.get_logger("lng")

# ---------------------------------------------------------------------------
# Source configuration
# ---------------------------------------------------------------------------

# This is the site's own publishable ("anon") key, extracted from its public JS
# bundle. It grants read-only access to public tables and is served to every
# visitor's browser, so it is not a secret. Overridable in case it is rotated.
SUPABASE_URL = os.environ.get(
    "LNG_SUPABASE_URL", "https://oycvombhvuvatzperjtm.supabase.co"
).rstrip("/")
SUPABASE_ANON_KEY = os.environ.get(
    "LNG_SUPABASE_ANON_KEY",
    "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9"
    ".eyJpc3MiOiJzdXBhYmFzZSIsInJlZiI6Im95Y3ZvbWJodnV2YXR6cGVyanRtIiwicm9sZSI6ImFub24i"
    "LCJpYXQiOjE3NjU3OTIxMDIsImV4cCI6MjA4MTM2ODEwMn0"
    ".YCxQJdZEjhH-l_jWqOE0YYsYjaJm15ZVQ5wbI9XbjHs",
)

TABLE = "lng_price_assessments"

# Upstream benchmark code -> InfluxDB measurement name. The table also carries
# HH (Henry Hub, already sourced from FRED) and NBP (UK), which we do not store.
BENCHMARKS = {"JKM": "jkm_price", "TTF": "ttf_price"}

# Sanity band for a benchmark quote in USD/MMBtu. Historic JKM/TTF prints have
# ranged roughly 2-70; anything outside this is a data error, not a market move.
MIN_PLAUSIBLE_PRICE = 0.5
MAX_PLAUSIBLE_PRICE = 100.0

# Politeness / safety cap. At ~4 rows per publishing day this covers well over a
# year, far more than the InfluxDB retention window keeps.
MAX_ROWS = 2000

HEADERS = {
    "apikey": SUPABASE_ANON_KEY,
    "Authorization": f"Bearer {SUPABASE_ANON_KEY}",
    "Accept": "application/json",
}


# ---------------------------------------------------------------------------
# Fetching
# ---------------------------------------------------------------------------

def build_url() -> str:
    """Build the PostgREST query for published JKM/TTF rows within retention."""
    cutoff = common.retention_cutoff().date().isoformat()
    benchmarks = ",".join(BENCHMARKS)
    return (
        f"{SUPABASE_URL}/rest/v1/{TABLE}"
        "?select=benchmark,assessment_date,price,unit,native_price,status"
        "&status=eq.published"
        f"&benchmark=in.({benchmarks})"
        f"&assessment_date=gte.{cutoff}"
        "&order=assessment_date.asc"
        f"&limit={MAX_ROWS}"
    )


def fetch_assessments() -> List[dict]:
    response = common.http_get(build_url(), headers=HEADERS, logger=logger)
    try:
        rows = response.json()
    except ValueError as exc:
        raise common.ParseError(f"Supabase response was not JSON: {exc}") from exc

    if not isinstance(rows, list):
        raise common.ParseError(f"Expected a JSON array, got {type(rows).__name__}: {rows}")

    logger.info("Fetched %d published assessment rows", len(rows))
    return rows


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------

def build_points(rows: List[dict]) -> List[Point]:
    """Convert assessment rows into InfluxDB points.

    The `price` column is always USD/MMBtu. The `unit` column is unreliable
    free text — it has been seen as "USD/MMBtu", "MMBtu", and even "EUR/MWh" on
    a row whose price was plainly still USD/MMBtu (the genuine native quote
    lives in `native_price`). So `unit` is deliberately ignored rather than
    used to convert, which would silently corrupt the series. Implausible
    values are rejected instead.

    Timestamps are pinned to 12:00 UTC on the assessment date so repeated
    scrapes of the same day produce the same point (InfluxDB deduplicates on
    measurement + tag set + timestamp).
    """
    points: List[Point] = []
    rejected = 0
    per_benchmark: Dict[str, int] = {code: 0 for code in BENCHMARKS}

    for row in rows:
        benchmark = row.get("benchmark")
        measurement = BENCHMARKS.get(benchmark)
        if measurement is None:
            continue

        raw_price = row.get("price")
        raw_date = row.get("assessment_date")

        try:
            price = float(raw_price)
            date = datetime.strptime(raw_date, "%Y-%m-%d")
        except (TypeError, ValueError):
            logger.warning("Skipping malformed %s row: %r", benchmark, row)
            rejected += 1
            continue

        if not MIN_PLAUSIBLE_PRICE <= price <= MAX_PLAUSIBLE_PRICE:
            logger.warning(
                "Rejecting implausible %s price %.4f on %s (unit=%r, native=%r)",
                benchmark, price, raw_date, row.get("unit"), row.get("native_price"),
            )
            rejected += 1
            continue

        ts = date.replace(hour=12, tzinfo=timezone.utc)
        points.append(Point(measurement).time(ts).field("price", price))
        per_benchmark[benchmark] += 1

    logger.info(
        "Built points per benchmark: %s (rejected %d rows)",
        ", ".join(f"{k}={v}" for k, v in per_benchmark.items()),
        rejected,
    )

    missing = [code for code, count in per_benchmark.items() if count == 0]
    if missing:
        # The table exists and returned rows, but a benchmark we depend on is
        # absent — a schema or coverage change worth a code-level look.
        raise common.ParseError(
            f"No usable rows for {', '.join(missing)} in {len(rows)} returned rows"
        )

    return points


def scrape() -> int:
    rows = fetch_assessments()
    if not rows:
        raise common.ParseError("Supabase returned no published assessments")

    points = build_points(rows)
    logger.info("Built %d InfluxDB points (JKM + TTF)", len(points))
    return common.write_points(points, logger=logger)


if __name__ == "__main__":
    common.run("lng", scrape)
