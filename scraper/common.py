#!/usr/bin/env python3
"""Shared helpers for Grafainance scrapers.

Every scraper's entry point goes through `run()`, which times the scrape,
classifies any failure, and writes a `scraper_run` heartbeat point to InfluxDB.
Grafana's provisioned alert rules read that measurement, so a scraper that dies
silently still produces an alert.

Heartbeat schema
----------------
    measurement: scraper_run
    tags:        source, status
    fields:      success (0|1), duration_seconds (float), points_written (int)
    time:        run start, UTC, untruncated

`status` is a tag so alert rules can match a specific failure mode. A
`parse_error` means an upstream response changed shape and the scraper needs
code changes; a `fetch_error` is usually transient. Those want different
responses, which is why they are not collapsed into a single failure flag.

Environment Variables:
    INFLUX_URL      - InfluxDB URL (default: http://localhost:8086)
    INFLUX_TOKEN    - InfluxDB authentication token
    INFLUX_ORG      - InfluxDB organization (default: grafainance)
    INFLUX_BUCKET   - InfluxDB bucket (default: market_sentiment)
"""

import logging
import os
import sys
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Callable, List, Optional

import requests
from influxdb_client import InfluxDBClient, Point
from influxdb_client.client.write_api import SYNCHRONOUS

# --- Configuration ---------------------------------------------------------

INFLUX_URL = os.environ.get("INFLUX_URL", "http://localhost:8086")
INFLUX_TOKEN = os.environ.get("INFLUX_TOKEN", "")
INFLUX_ORG = os.environ.get("INFLUX_ORG", "grafainance")
INFLUX_BUCKET = os.environ.get("INFLUX_BUCKET", "market_sentiment")

MAX_RETRIES = int(os.environ.get("SCRAPER_MAX_RETRIES", "3"))
RETRY_BASE_DELAY = int(os.environ.get("SCRAPER_RETRY_BASE_DELAY", "5"))

# InfluxDB rejects the ENTIRE write batch with a 422 if any point predates the
# bucket's retention window, so scrapers must not build such points in the
# first place. Must match DOCKER_INFLUXDB_INIT_RETENTION in docker-compose.yml.
RETENTION_DAYS = int(os.environ.get("INFLUX_RETENTION_DAYS", "365"))
# Margin so a long-running scrape cannot cross the boundary mid-flight.
RETENTION_SAFETY_DAYS = 2

HEARTBEAT_MEASUREMENT = "scraper_run"

LOG_FORMAT = "%(asctime)s - %(name)s - %(levelname)s - %(message)s"

# Every source expected to run on the schedule in scraper/crontab. The
# container healthcheck reads this, and tests/test_scheduler.py asserts it
# matches both the crontab and the source names the scrapers actually pass to
# run(), so the three cannot drift.
SCHEDULED_SOURCES = ("fear_greed", "fred_series", "aeco", "lng")

# Each run touches a marker file here. This is what the container healthcheck
# inspects — see healthcheck.py for why it does not query InfluxDB instead.
STATE_DIR = os.environ.get("SCRAPER_STATE_DIR", "/app/state")


# --- Failure classification ------------------------------------------------


class ScrapeError(Exception):
    """Base class for failures that should be reported in the heartbeat."""

    status = "error"


class FetchError(ScrapeError):
    """Upstream was unreachable, timed out, or returned an HTTP error."""

    status = "fetch_error"


class ParseError(ScrapeError):
    """Upstream responded but the payload did not have the expected shape."""

    status = "parse_error"


class WriteError(ScrapeError):
    """InfluxDB was unreachable or rejected the write."""

    status = "write_error"


# --- Logging ---------------------------------------------------------------


def get_logger(name: str) -> logging.Logger:
    logging.basicConfig(level=logging.INFO, format=LOG_FORMAT)
    return logging.getLogger(name)


# --- Retention -------------------------------------------------------------


def marker_path(source: str) -> str:
    """Path of the marker file recording when `source` last ran."""
    return os.path.join(STATE_DIR, f"{source}.last")


def _write_marker(source: str, logger: logging.Logger) -> None:
    """Record that this source ran, successfully or not.

    Never raises. Written for failures too: it answers "is the scheduler still
    firing this job", which is a different question from "did the job succeed"
    (that is the heartbeat's `status` tag).
    """
    try:
        os.makedirs(STATE_DIR, exist_ok=True)
        with open(marker_path(source), "w") as handle:
            handle.write(datetime.now(timezone.utc).isoformat())
    except OSError as exc:
        logger.warning("Could not update run marker for %s: %s", source, exc)


def retention_cutoff() -> datetime:
    """Oldest timestamp InfluxDB will accept, minus a safety margin.

    Scrapers that can reach back in time must clamp their requests to this,
    because InfluxDB rejects a whole batch when any single point is older than
    the retention policy allows.
    """
    return datetime.now(timezone.utc) - timedelta(
        days=RETENTION_DAYS - RETENTION_SAFETY_DAYS
    )


# --- HTTP ------------------------------------------------------------------


def http_get(
    url: str,
    *,
    headers: Optional[dict] = None,
    timeout: int = 20,
    logger: Optional[logging.Logger] = None,
    **kwargs,
) -> requests.Response:
    """GET with retries and exponential backoff.

    Raises FetchError once the retries are exhausted.
    """
    log = logger or get_logger("http")

    for attempt in range(1, MAX_RETRIES + 1):
        try:
            response = requests.get(url, headers=headers, timeout=timeout, **kwargs)
            response.raise_for_status()
            return response
        except requests.Timeout:
            log.warning("Timeout for %s (attempt %d/%d)", url, attempt, MAX_RETRIES)
        except requests.RequestException as exc:
            log.warning("HTTP error for %s (attempt %d/%d): %s", url, attempt, MAX_RETRIES, exc)

        if attempt < MAX_RETRIES:
            delay = RETRY_BASE_DELAY * (2 ** (attempt - 1))
            log.info("Retrying in %ds...", delay)
            time.sleep(delay)

    raise FetchError(f"Failed to fetch {url} after {MAX_RETRIES} attempts")


# --- InfluxDB --------------------------------------------------------------


@contextmanager
def influx_client():
    if not INFLUX_TOKEN:
        raise WriteError("INFLUX_TOKEN environment variable not set")
    with InfluxDBClient(url=INFLUX_URL, token=INFLUX_TOKEN, org=INFLUX_ORG) as client:
        yield client


def write_points(points: List[Point], logger: Optional[logging.Logger] = None) -> int:
    """Write points to InfluxDB and return how many were written.

    Raises WriteError on any failure.
    """
    log = logger or get_logger("influx")

    if not points:
        log.info("No points to write")
        return 0

    try:
        with influx_client() as client:
            health = client.health()
            if health.status != "pass":
                raise WriteError(f"InfluxDB health check failed: {health.message}")
            client.write_api(write_options=SYNCHRONOUS).write(
                bucket=INFLUX_BUCKET, record=points
            )
    except WriteError:
        raise
    except Exception as exc:
        raise WriteError(f"InfluxDB write failed: {exc}") from exc

    log.info("Wrote %d points to InfluxDB", len(points))
    return len(points)


def _write_heartbeat(
    source: str,
    status: str,
    started_at: datetime,
    duration_seconds: float,
    points_written: int,
    logger: logging.Logger,
) -> None:
    """Record the outcome of a scrape. Never raises — a failed heartbeat must
    not mask the scrape result, and the staleness alerts cover the case where
    InfluxDB itself is the thing that is down."""
    point = (
        Point(HEARTBEAT_MEASUREMENT)
        .time(started_at)
        .tag("source", source)
        .tag("status", status)
        .field("success", 1 if status == "ok" else 0)
        .field("duration_seconds", round(float(duration_seconds), 3))
        .field("points_written", int(points_written))
    )

    try:
        # Deliberately skips the health check that write_points() does, to
        # maximise the chance the heartbeat lands on a degraded InfluxDB.
        with influx_client() as client:
            client.write_api(write_options=SYNCHRONOUS).write(
                bucket=INFLUX_BUCKET, record=point
            )
        logger.info(
            "Heartbeat: source=%s status=%s points=%d duration=%.1fs",
            source,
            status,
            points_written,
            duration_seconds,
        )
    except Exception as exc:
        logger.error("Could not write heartbeat for %s (%s): %s", source, status, exc)


# --- Entry point wrapper ---------------------------------------------------


def run(source: str, scrape: Callable[[], int]) -> None:
    """Run a scrape function, write its heartbeat, and exit with its status.

    `scrape` returns the number of points written and raises a ScrapeError
    subclass to signal a classified failure. Exits 0 on success, 1 otherwise,
    so the scheduler and container healthcheck can see the result.
    """
    logger = get_logger(source)
    started_at = datetime.now(timezone.utc)
    started_monotonic = time.monotonic()

    status = "ok"
    points_written = 0

    try:
        points_written = scrape() or 0
    except ScrapeError as exc:
        status = exc.status
        logger.error("%s failed (%s): %s", source, status, exc)
    except Exception as exc:  # noqa: BLE001 - last resort, must still heartbeat
        status = "error"
        logger.exception("%s failed with an unhandled error: %s", source, exc)

    duration = time.monotonic() - started_monotonic
    _write_heartbeat(source, status, started_at, duration, points_written, logger)
    _write_marker(source, logger)

    if status == "ok":
        logger.info(
            "%s completed successfully (%d points, %.1fs)", source, points_written, duration
        )
        sys.exit(0)

    sys.exit(1)
