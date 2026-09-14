#!/usr/bin/env python3
"""Grafainance FRED Series Scraper

Pulls the FRED series that alert rules depend on through the api-proxy and
stores them in InfluxDB.

Why this exists: the VIX and yield-curve panels read FRED live through the
Infinity datasource. Alerting directly on those queries would burn FRED quota
on every rule evaluation and would fire spuriously whenever the proxy hiccups.
Mirroring the series into InfluxDB gives alert rules a stable, local target,
and doubles as the "cached last-known-good value" fallback in PRD section 4.2.

Measurement written
-------------------
  fred_series   tag: series_id   field: value

Timestamps are pinned to 12:00 UTC on the observation date, matching the
dedup strategy used by the other scrapers (InfluxDB deduplicates on
measurement + tag set + timestamp, so re-scraping is idempotent).

Usage:
    python fred_series_scraper.py

Environment Variables:
    PROXY_URL       - api-proxy base URL (default: http://api-proxy:8080)
    INFLUX_URL      - InfluxDB URL (default: http://localhost:8086)
    INFLUX_TOKEN    - InfluxDB authentication token
    INFLUX_ORG      - InfluxDB organization (default: grafainance)
    INFLUX_BUCKET   - InfluxDB bucket (default: market_sentiment)
"""

import os
from datetime import datetime, timezone
from typing import List

from influxdb_client import Point

import common

logger = common.get_logger("fred_series")

PROXY_URL = os.environ.get("PROXY_URL", "http://api-proxy:8080").rstrip("/")

# series_id -> number of most recent observations to pull.
# The daily series get a year of history so the first run backfills the
# dashboards; GDPNOW is revised a handful of times per quarter.
SERIES = {
    "VIXCLS": 365,
    "T10Y2Y": 365,
    "DGS10": 365,
    "DGS2": 365,
    "DGS30": 365,
    "GDPNOW": 40,
}

HEADERS = {"Accept": "application/json"}


def build_url(series_id: str, limit: int) -> str:
    return (
        f"{PROXY_URL}/fred/fred/series/observations"
        f"?series_id={series_id}&file_type=json&sort_order=desc&limit={limit}"
    )


def parse_observations(payload: dict, series_id: str) -> List[Point]:
    """Convert a FRED observations payload into InfluxDB points.

    FRED reports missing values as the string "." — those are skipped rather
    than written as zero, which would corrupt the alert thresholds.
    """
    if not isinstance(payload, dict) or "observations" not in payload:
        raise common.ParseError(
            f"{series_id}: response has no 'observations' key (got {list(payload)[:5]})"
        )

    points: List[Point] = []
    skipped = 0

    for obs in payload["observations"]:
        raw_value = obs.get("value")
        raw_date = obs.get("date")

        if raw_value in (None, ".", ""):
            skipped += 1
            continue

        try:
            value = float(raw_value)
            date = datetime.strptime(raw_date, "%Y-%m-%d")
        except (TypeError, ValueError):
            logger.warning("%s: skipping malformed observation %r", series_id, obs)
            skipped += 1
            continue

        ts = date.replace(hour=12, tzinfo=timezone.utc)
        points.append(
            Point("fred_series").time(ts).tag("series_id", series_id).field("value", value)
        )

    if not points:
        raise common.ParseError(
            f"{series_id}: no usable observations in {len(payload['observations'])} rows"
        )

    logger.info("%s: %d points (%d skipped)", series_id, len(points), skipped)
    return points


def scrape() -> int:
    all_points: List[Point] = []
    failures: List[common.ScrapeError] = []

    for series_id, limit in SERIES.items():
        try:
            response = common.http_get(
                build_url(series_id, limit), headers=HEADERS, logger=logger
            )
            all_points.extend(parse_observations(response.json(), series_id))
        except common.ScrapeError as exc:
            logger.warning("Could not collect %s: %s", series_id, exc)
            failures.append(exc)
        except ValueError as exc:
            logger.warning("Could not decode %s response as JSON: %s", series_id, exc)
            failures.append(common.ParseError(f"{series_id}: invalid JSON ({exc})"))

    # A single failed series should not lose the others, but a run that
    # collected nothing is a failure worth alerting on.
    if not all_points:
        raise failures[0] if failures else common.ParseError("No FRED series collected")

    if failures:
        logger.warning("%d of %d series failed", len(failures), len(SERIES))

    return common.write_points(all_points, logger=logger)


if __name__ == "__main__":
    common.run("fred_series", scrape)
