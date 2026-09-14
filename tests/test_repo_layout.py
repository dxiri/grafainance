"""Repository invariants that are cheap to check and easy to break.

Phase 5 adds the real parser and proxy tests; these guard the Phase 0
scaffolding itself so `make test` is meaningful from day one.
"""

import json
import re

import pytest

PIN_RE = re.compile(r"^[A-Za-z0-9._-]+==[^\s;]+")
LOCKFILES = ["scraper/requirements.txt", "requirements-dev.txt"]

# The proxy injects credentials server-side, so no key parameter should ever
# appear in a dashboard URL. See api-proxy/proxy.py.
KEY_PARAM_RE = re.compile(r"[?&](apikey|api_key)=")


@pytest.mark.parametrize("lockfile", LOCKFILES)
def test_dependencies_are_exactly_pinned(repo_root, lockfile):
    for line in (repo_root / lockfile).read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        assert PIN_RE.match(line), f"{lockfile}: {line!r} is not pinned with =="


def test_dashboards_exist(dashboard_paths):
    assert dashboard_paths, "no dashboard JSON found under grafana/provisioning/dashboards"


def test_dashboards_are_valid_json(dashboard_paths):
    for path in dashboard_paths:
        json.loads(path.read_text())


def test_dashboards_are_provisioning_ready(dashboard_paths):
    """Grafana re-provisions cleanly only when id is null and version is reset."""
    for path in dashboard_paths:
        dash = json.loads(path.read_text())
        assert dash.get("id") is None, f"{path.name}: id must be null, got {dash.get('id')!r}"
        assert dash.get("version") == 1, f"{path.name}: version must be 1, got {dash.get('version')!r}"
        assert dash.get("uid"), f"{path.name}: missing uid"


def test_dashboards_contain_no_api_keys(dashboard_paths):
    for path in dashboard_paths:
        match = KEY_PARAM_RE.search(path.read_text())
        assert match is None, f"{path.name}: found {match.group(1)} in a dashboard URL"
