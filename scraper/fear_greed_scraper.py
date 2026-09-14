#!/usr/bin/env python3
"""
Grafainance Fear & Greed Index Scraper

Fetches the CNN Fear & Greed Index and pushes it to InfluxDB.
Designed to run as a cron job every 4 hours.

Usage:
    python fear_greed_scraper.py

Environment Variables:
    INFLUX_URL      - InfluxDB URL (default: http://localhost:8086)
    INFLUX_TOKEN    - InfluxDB authentication token
    INFLUX_ORG      - InfluxDB organization (default: grafainance)
    INFLUX_BUCKET   - InfluxDB bucket (default: market_sentiment)
"""

import json
import time
from datetime import datetime, timezone
from typing import Any, Dict

import requests
from influxdb_client import Point

import common

logger = common.get_logger("fear_greed")

# CNN Fear & Greed endpoint
FEAR_GREED_URL = "https://production.dataviz.cnn.io/index/fearandgreed/graphdata"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Accept": "application/json",
    "Referer": "https://www.cnn.com/markets/fear-and-greed"
}


def get_fear_greed() -> Dict[str, Any]:
    """
    Fetch the current Fear & Greed index from CNN with retry logic.

    Returns:
        Dictionary with score, rating, and historical values.

    Raises:
        common.FetchError: upstream unreachable after retries.
        common.ParseError: response did not have the expected shape.
    """
    for attempt in range(1, common.MAX_RETRIES + 1):
        try:
            response = requests.get(
                FEAR_GREED_URL,
                headers=HEADERS,
                timeout=15
            )
            response.raise_for_status()
            data = response.json()

            # Extract current values
            fear_greed_data = data.get('fear_and_greed', {})
            if not fear_greed_data:
                raise common.ParseError(
                    "response has no 'fear_and_greed' object "
                    f"(top-level keys: {list(data)[:5]})"
                )

            result = {
                "score": float(fear_greed_data.get('score', 0)),
                "rating": fear_greed_data.get('rating', 'Unknown'),
                "timestamp": fear_greed_data.get(
                    'timestamp', datetime.now(timezone.utc).isoformat()
                ),
                "previous_close": float(fear_greed_data.get('previous_close', 0)),
                "previous_1_week": float(fear_greed_data.get('previous_1_week', 0)),
                "previous_1_month": float(fear_greed_data.get('previous_1_month', 0)),
                "previous_1_year": float(fear_greed_data.get('previous_1_year', 0)),
            }

            logger.info(f"Fetched Fear & Greed: {result['score']} ({result['rating']})")
            return result

        except requests.Timeout:
            logger.warning(f"Request timed out (attempt {attempt}/{common.MAX_RETRIES})")
        except requests.RequestException as e:
            logger.warning(f"HTTP error (attempt {attempt}/{common.MAX_RETRIES}): {e}")
        except (KeyError, ValueError, json.JSONDecodeError) as e:
            # Don't retry parse errors — the payload shape changed.
            raise common.ParseError(f"Error parsing Fear & Greed response: {e}") from e

        if attempt < common.MAX_RETRIES:
            delay = common.RETRY_BASE_DELAY * (2 ** (attempt - 1))
            logger.info(f"Retrying in {delay}s...")
            time.sleep(delay)

    raise common.FetchError(f"Failed after {common.MAX_RETRIES} attempts")


def build_point(data: Dict[str, Any]) -> Point:
    """
    Build the InfluxDB point for a Fear & Greed reading.

    The CNN timestamp is truncated to the hour so that repeated fetches of the
    same data produce the same point (InfluxDB deduplicates on
    measurement + tag set + timestamp).

    NOTE: 'rating' is a field (not a tag) so the same timestamp always maps to
    one point regardless of rating text changes.
    """
    try:
        ts = datetime.fromisoformat(
            data["timestamp"].replace("Z", "+00:00")
        ).replace(minute=0, second=0, microsecond=0)
    except (ValueError, AttributeError):
        ts = datetime.now(timezone.utc).replace(
            minute=0, second=0, microsecond=0
        )

    return Point("fear_greed") \
        .time(ts) \
        .field("score", data["score"]) \
        .field("rating", data["rating"]) \
        .field("previous_close", data["previous_close"]) \
        .field("previous_1_week", data["previous_1_week"]) \
        .field("previous_1_month", data["previous_1_month"]) \
        .field("previous_1_year", data["previous_1_year"])


def scrape() -> int:
    data = get_fear_greed()
    logger.info(f"Current data: {json.dumps(data, indent=2)}")
    return common.write_points([build_point(data)], logger=logger)


if __name__ == "__main__":
    common.run("fear_greed", scrape)
