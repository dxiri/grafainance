"""Tests for the shared scraper wrapper and the FRED series parser.

The heartbeat is what every alert rule keys off, so the mapping from failure
type to `status` tag is the highest-value thing to pin down here.
"""

from datetime import datetime, timezone

import pytest

import common
import fred_series_scraper


@pytest.fixture
def captured_heartbeat(monkeypatch):
    """Replace the InfluxDB heartbeat write with a recorder."""
    recorded = {}

    def fake_heartbeat(source, status, started_at, duration_seconds, points_written, logger):
        recorded.update(
            source=source,
            status=status,
            started_at=started_at,
            duration_seconds=duration_seconds,
            points_written=points_written,
        )

    monkeypatch.setattr(common, "_write_heartbeat", fake_heartbeat)
    return recorded


def run_and_capture(source, scrape, captured_heartbeat):
    with pytest.raises(SystemExit) as exc:
        common.run(source, scrape)
    return exc.value.code, captured_heartbeat


# --- Failure classification ------------------------------------------------


def test_error_statuses_are_distinct():
    statuses = {
        common.ScrapeError.status,
        common.FetchError.status,
        common.ParseError.status,
        common.WriteError.status,
    }
    assert statuses == {"error", "fetch_error", "parse_error", "write_error"}


def test_successful_scrape_exits_zero_and_records_points(captured_heartbeat):
    code, hb = run_and_capture("demo", lambda: 42, captured_heartbeat)
    assert code == 0
    assert hb["status"] == "ok"
    assert hb["points_written"] == 42
    assert hb["source"] == "demo"


def test_scrape_returning_none_is_treated_as_zero_points(captured_heartbeat):
    code, hb = run_and_capture("demo", lambda: None, captured_heartbeat)
    assert code == 0
    assert hb["points_written"] == 0


@pytest.mark.parametrize(
    "exc,expected_status",
    [
        (common.FetchError("upstream down"), "fetch_error"),
        (common.ParseError("shape changed"), "parse_error"),
        (common.WriteError("influx down"), "write_error"),
        (common.ScrapeError("generic"), "error"),
    ],
)
def test_classified_failures_map_to_status_tag(captured_heartbeat, exc, expected_status):
    def scrape():
        raise exc

    code, hb = run_and_capture("demo", scrape, captured_heartbeat)
    assert code == 1
    assert hb["status"] == expected_status


def test_unexpected_exception_still_heartbeats(captured_heartbeat):
    """An unhandled error must not skip the heartbeat, or the scraper would
    look merely stale rather than broken."""

    def scrape():
        raise ZeroDivisionError("boom")

    code, hb = run_and_capture("demo", scrape, captured_heartbeat)
    assert code == 1
    assert hb["status"] == "error"


def test_heartbeat_records_a_utc_start_time(captured_heartbeat):
    run_and_capture("demo", lambda: 1, captured_heartbeat)
    assert captured_heartbeat["started_at"].tzinfo is timezone.utc


def test_write_points_with_empty_list_is_a_noop():
    assert common.write_points([]) == 0


# --- FRED series parser ----------------------------------------------------


def test_fred_parser_skips_missing_values():
    points = fred_series_scraper.parse_observations(
        {
            "observations": [
                {"date": "2026-09-11", "value": "16.32"},
                {"date": "2026-09-12", "value": "."},
                {"date": "2026-09-13", "value": "17.01"},
            ]
        },
        "VIXCLS",
    )
    assert len(points) == 2


def test_fred_parser_pins_observations_to_noon_utc():
    points = fred_series_scraper.parse_observations(
        {"observations": [{"date": "2026-09-11", "value": "16.32"}]}, "VIXCLS"
    )
    line = points[0].to_line_protocol()
    expected_ns = int(
        datetime(2026, 9, 11, 12, 0, tzinfo=timezone.utc).timestamp() * 1_000_000_000
    )
    assert str(expected_ns) in line
    assert "series_id=VIXCLS" in line


def test_fred_parser_rejects_a_response_without_observations():
    with pytest.raises(common.ParseError):
        fred_series_scraper.parse_observations({"error_code": 400}, "VIXCLS")


def test_fred_parser_rejects_an_all_missing_series():
    with pytest.raises(common.ParseError):
        fred_series_scraper.parse_observations(
            {"observations": [{"date": "2026-09-11", "value": "."}]}, "VIXCLS"
        )


def test_fred_parser_skips_malformed_rows_without_failing():
    points = fred_series_scraper.parse_observations(
        {
            "observations": [
                {"date": "not-a-date", "value": "1.0"},
                {"date": "2026-09-11", "value": "not-a-number"},
                {"date": "2026-09-12", "value": "3.5"},
            ]
        },
        "DGS10",
    )
    assert len(points) == 1


def test_fred_urls_route_through_the_proxy():
    url = fred_series_scraper.build_url("T10Y2Y", 365)
    assert url.startswith(fred_series_scraper.PROXY_URL + "/fred/fred/series/observations")
    assert "series_id=T10Y2Y" in url
    assert "api_key" not in url, "the proxy injects the key; it must not be in the URL"
