"""Shared pytest fixtures for the Grafainance test suite."""

import json
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
DASHBOARD_DIR = REPO_ROOT / "grafana" / "provisioning" / "dashboards"
FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures"


@pytest.fixture(scope="session")
def repo_root() -> Path:
    return REPO_ROOT


@pytest.fixture(scope="session")
def dashboard_paths() -> list[Path]:
    return sorted(DASHBOARD_DIR.glob("*.json"))


@pytest.fixture
def load_fixture():
    """Read a captured upstream payload from tests/fixtures/.

    Returns the parsed object for .json files and raw text otherwise, so the
    same fixture loader works for both API responses and scraped JS bundles.
    """

    def _load(name: str):
        path = FIXTURE_DIR / name
        if not path.exists():
            pytest.fail(f"Missing test fixture: {path.relative_to(REPO_ROOT)}")
        text = path.read_text()
        return json.loads(text) if path.suffix == ".json" else text

    return _load
