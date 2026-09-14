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

SERIES = ("VIXCLS", "T10Y2Y", "DGS10", "DGS2", "DGS30", "GDPNOW")

HEADERS = {"Accept": "application/json"}

# Safety cap. The observation_start window bounds this to ~365 rows for a daily
# series; the cap only guards against an unexpected upstream change.
MAX_OBSERVATIONS = 1000


def build_url(series_id: str) -> str:
    """Build a FRED observations URL bounded by the InfluxDB retention window.

    Bounding by DATE rather than by row count is essential. An earlier version
    used `limit=365`, but FRED counts *observations*, and daily economic series
    only publish on business days — so 365 observations reach back about 17
    months. Everything past the 365-day retention boundary made InfluxDB reject
    the entire batch with a 422, and the scraper wrote nothing at all.
    """
    start = common.retention_cutoff().date().isoformat()
    return (
        f"{PROXY_URL}/fred/fred/series/observations"
        f"?series_id={series_id}&file_type=json&sort_order=asc"
        f"&observation_start={start}&limit={MAX_OBSERVATIONS}"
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
    too_old = 0
    cutoff = common.retention_cutoff()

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

        # Belt and braces alongside observation_start: one point past the
        # retention boundary makes InfluxDB reject the whole batch.
        if ts < cutoff:
            too_old += 1
            continue

        points.append(
            Point("fred_series").time(ts).tag("series_id", series_id).field("value", value)
        )

    if not points:
        raise common.ParseError(
            f"{series_id}: no usable observations in {len(payload['observations'])} rows"
        )

    if too_old:
        logger.warning(
            "%s: dropped %d observations older than the retention window", series_id, too_old
        )

    logger.info("%s: %d points (%d missing, %d too old)", series_id, len(points), skipped, too_old)
    return points


def scrape() -> int:
    all_points: List[Point] = []
    failures: List[common.ScrapeError] = []

    for series_id in SERIES:
        try:
            response = common.http_get(
                build_url(series_id), headers=HEADERS, logger=logger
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
