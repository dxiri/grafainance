"""Tests for the shared scraper wrapper and the FRED series parser.

The heartbeat is what every alert rule keys off, so the mapping from failure
type to `status` tag is the highest-value thing to pin down here.
"""

from datetime import datetime, timedelta, timezone

import pytest

import common
import fred_series_scraper
import lng_price_scraper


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
    url = fred_series_scraper.build_url("T10Y2Y")
    assert url.startswith(fred_series_scraper.PROXY_URL + "/fred/fred/series/observations")
    assert "series_id=T10Y2Y" in url
    assert "api_key" not in url, "the proxy injects the key; it must not be in the URL"


# --- Retention handling ----------------------------------------------------
#
# Regression tests for a real outage: FRED was requested with `limit=365`, but
# FRED counts observations and daily series only publish on business days, so
# 365 observations reached back ~17 months. Points older than the 365-day
# retention window made InfluxDB reject the ENTIRE batch with a 422, and the
# scraper wrote nothing at all.


def test_retention_cutoff_is_inside_the_retention_window():
    age_days = (datetime.now(timezone.utc) - common.retention_cutoff()).total_seconds() / 86400
    assert age_days < common.RETENTION_DAYS, "cutoff must be newer than the retention boundary"
    assert age_days == pytest.approx(
        common.RETENTION_DAYS - common.RETENTION_SAFETY_DAYS, abs=0.01
    )


def test_fred_url_is_bounded_by_date_not_row_count():
    url = fred_series_scraper.build_url("VIXCLS")
    assert "observation_start=" in url, "must bound by date to stay inside retention"
    assert "limit=365" not in url, "row-count bounding is what caused the 422 outage"
    cutoff = common.retention_cutoff().date().isoformat()
    assert f"observation_start={cutoff}" in url


def test_fred_parser_drops_observations_older_than_retention():
    """A single out-of-retention point would fail the whole batch."""
    stale = (datetime.now(timezone.utc) - timedelta(days=common.RETENTION_DAYS + 30)).date()
    fresh = (datetime.now(timezone.utc) - timedelta(days=5)).date()
    points = fred_series_scraper.parse_observations(
        {
            "observations": [
                {"date": stale.isoformat(), "value": "1.0"},
                {"date": fresh.isoformat(), "value": "2.0"},
            ]
        },
        "GDPNOW",
    )
    assert len(points) == 1
    assert "value=2" in points[0].to_line_protocol()


# --- LNG Supabase parser ---------------------------------------------------


def lng_row(benchmark, date, price, **kw):
    row = {
        "benchmark": benchmark,
        "assessment_date": date,
        "price": price,
        "unit": "USD/MMBtu",
        "native_price": None,
        "status": "published",
    }
    row.update(kw)
    return row


def test_lng_builds_one_point_per_benchmark_per_day():
    points = lng_price_scraper.build_points(
        [
            lng_row("JKM", "2026-09-14", 24.89),
            lng_row("TTF", "2026-09-14", 27.03),
        ]
    )
    measurements = sorted(p.to_line_protocol().split(",")[0].split(" ")[0] for p in points)
    assert measurements == ["jkm_price", "ttf_price"]


def test_lng_ignores_the_unreliable_unit_column():
    """Observed upstream: a TTF row labelled EUR/MWh whose price was plainly
    still USD/MMBtu (native_price held the real EUR quote). Converting on
    `unit` would silently corrupt the series, so `unit` must be ignored."""
    points = lng_price_scraper.build_points(
        [
            lng_row("JKM", "2026-09-14", 24.89, unit="MMBtu"),
            lng_row("TTF", "2026-09-02", 25.25, unit="EUR/MWh", native_price="€74.335/MWh"),
        ]
    )
    assert len(points) == 2
    ttf = next(p for p in points if p.to_line_protocol().startswith("ttf_price"))
    assert "price=25.25" in ttf.to_line_protocol(), "price must be stored verbatim"


def test_lng_rejects_implausible_prices():
    points = lng_price_scraper.build_points(
        [
            lng_row("JKM", "2026-09-14", 24.89),
            lng_row("JKM", "2026-09-13", 79.52 * 100),  # unit slip, not a market move
            lng_row("TTF", "2026-09-14", 27.03),
        ]
    )
    assert len(points) == 2


def test_lng_pins_assessments_to_noon_utc():
    points = lng_price_scraper.build_points(
        [lng_row("JKM", "2026-09-14", 24.89), lng_row("TTF", "2026-09-14", 27.03)]
    )
    expected_ns = int(
        datetime(2026, 9, 14, 12, 0, tzinfo=timezone.utc).timestamp() * 1_000_000_000
    )
    assert all(str(expected_ns) in p.to_line_protocol() for p in points)


def test_lng_ignores_benchmarks_we_do_not_store():
    """The table also carries HH and NBP; those must not create measurements."""
    points = lng_price_scraper.build_points(
        [
            lng_row("JKM", "2026-09-14", 24.89),
            lng_row("TTF", "2026-09-14", 27.03),
            lng_row("HH", "2026-09-14", 2.83),
            lng_row("NBP", "2026-09-14", 26.79),
        ]
    )
    assert len(points) == 2


def test_lng_fails_when_a_required_benchmark_is_absent():
    """Rows came back but JKM is missing — a coverage or schema change that
    needs a human, so it must surface as parse_error rather than partial data."""
    with pytest.raises(common.ParseError, match="JKM"):
        lng_price_scraper.build_points([lng_row("TTF", "2026-09-14", 27.03)])


def test_lng_skips_malformed_rows():
    points = lng_price_scraper.build_points(
        [
            lng_row("JKM", "2026-09-14", 24.89),
            lng_row("JKM", "not-a-date", 24.0),
            lng_row("JKM", "2026-09-13", None),
            lng_row("TTF", "2026-09-14", 27.03),
        ]
    )
    assert len(points) == 2


def test_lng_query_is_bounded_and_filters_to_published():
    url = lng_price_scraper.build_url()
    assert "status=eq.published" in url
    assert "benchmark=in.(JKM,TTF)" in url
    assert f"assessment_date=gte.{common.retention_cutoff().date().isoformat()}" in url
    assert "order=assessment_date.asc" in url
