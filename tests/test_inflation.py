"""The Truflation inflation section exists in four places that must agree:
the scraper's INFLATION_SERIES, the stat/timeseries targets in
macro-yields.json, the Data Freshness query, and the README. Grafana cannot
check any of this at boot, so pin it here.
"""

import json
import re

import pytest

import fred_series_scraper

MACRO = "grafana/provisioning/dashboards/macro-yields.json"


@pytest.fixture(scope="module")
def dash(repo_root):
    return json.loads((repo_root / MACRO).read_text())


def targets_of(dash):
    """All Infinity query targets on the dashboard, as (series_id, refId)."""
    found = []
    for panel in dash["panels"]:
        for target in panel.get("targets", []):
            url = target.get("url", "")
            match = re.search(r"series_id=([A-Z0-9]+)", url)
            if match:
                found.append((match.group(1), target["refId"], panel.get("id")))
    return found


def test_inflation_series_are_mirrored_to_influx():
    assert set(fred_series_scraper.INFLATION_SERIES) == {
        "TRUCPIUS",
        "TRUCPICUS",
        "TRUCPITRIMUS",
        "TRUBLSDIV",
        "TRUCPIUK",
    }
    for series in fred_series_scraper.INFLATION_SERIES:
        assert series in fred_series_scraper.SERIES


def test_inflation_series_are_not_treated_as_yield_levels():
    """A 3% inflation print must never fire the 6.75% bond yield alert."""
    assert set(fred_series_scraper.INFLATION_SERIES).isdisjoint(
        fred_series_scraper.YIELD_SERIES
    )


@pytest.mark.parametrize("series", fred_series_scraper.INFLATION_SERIES)
def test_every_inflation_series_has_a_dashboard_panel(dash, series):
    assert series in {s for s, _, _ in targets_of(dash)}, (
        f"{series} is scraped but never shown on the Macro & Yields dashboard"
    )


def test_freshness_panel_covers_every_inflation_series(dash):
    """The Data Freshness tiles are hand-written Flux; a new series that is
    absent there silently has no staleness readout."""
    freshness = next(p for p in dash["panels"] if p.get("id") == 104)
    query = freshness["targets"][0]["query"]
    for series in fred_series_scraper.INFLATION_SERIES:
        assert f'age(sid: "{series}"' in query, f"{series} missing from Data Freshness"


def test_inflation_section_is_its_own_row_and_has_an_explainer(dash):
    rows = [p for p in dash["panels"] if p.get("type") == "row"]
    assert any("Inflation" in (r.get("title") or "") for r in rows)

    explainer = next(
        (p for p in dash["panels"] if p.get("type") == "text"
         and "Inflation" in (p.get("title") or "")),
        None,
    )
    assert explainer is not None, "inflation section has no explanatory text panel"
    content = explainer["options"]["content"]
    for phrase in ("Headline", "Core", "Trimmed", "Divergence"):
        assert phrase in content, f"explainer does not mention {phrase}"


def test_panel_ids_are_unique(dash):
    ids = [p["id"] for p in dash["panels"] if p.get("id")]
    assert len(ids) == len(set(ids)), "duplicate panel id"
