"""Tests for the supercronic schedule and the container healthcheck.

The schedule is expressed in four places that must agree: scraper/crontab,
entrypoint.sh's startup pass, the `source` name each scraper passes to
common.run(), and common.SCHEDULED_SOURCES (which the healthcheck reads). None
of that is checkable at runtime without deploying, so it is pinned here.
"""

import os
import re
import time

import pytest

import common
import healthcheck

CRON_FIELDS = 5
SCRAPER_DIR = "scraper"


@pytest.fixture(scope="module")
def crontab_lines(repo_root):
    text = (repo_root / SCRAPER_DIR / "crontab").read_text()
    return [
        line.strip()
        for line in text.splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]


@pytest.fixture(scope="module")
def scheduled_scripts(crontab_lines):
    scripts = []
    for line in crontab_lines:
        parts = line.split()
        command = " ".join(parts[CRON_FIELDS:])
        match = re.search(r"([A-Za-z0-9_]+\.py)", command)
        assert match, f"crontab entry schedules no .py script: {line!r}"
        scripts.append(match.group(1))
    return scripts


@pytest.fixture(scope="module")
def source_by_script(repo_root):
    """Map each scraper script to the source name it passes to common.run()."""
    mapping = {}
    for path in sorted((repo_root / SCRAPER_DIR).glob("*_scraper.py")):
        match = re.search(r'common\.run\(\s*"([a-z_]+)"', path.read_text())
        assert match, f"{path.name} does not call common.run() with a literal source"
        mapping[path.name] = match.group(1)
    return mapping


# --- Crontab shape ---------------------------------------------------------


def test_crontab_entries_have_five_schedule_fields(crontab_lines):
    for line in crontab_lines:
        parts = line.split()
        assert len(parts) > CRON_FIELDS, f"crontab entry has no command: {line!r}"
        for field in parts[:CRON_FIELDS]:
            assert re.fullmatch(r"[\d*/,\-]+", field), (
                f"unparseable cron field {field!r} in {line!r}"
            )


def test_scheduled_scripts_exist(repo_root, scheduled_scripts):
    for script in scheduled_scripts:
        assert (repo_root / SCRAPER_DIR / script).exists(), f"{script} is scheduled but missing"


def test_every_scraper_is_scheduled(source_by_script, scheduled_scripts):
    assert set(scheduled_scripts) == set(source_by_script), (
        "a scraper exists that the crontab never runs, or vice versa"
    )


def test_schedule_is_staggered(crontab_lines):
    """Staggering is the whole point of the swap: the old sleep-loop ran all
    four back-to-back with no jitter."""
    minutes = [line.split()[0] for line in crontab_lines]
    assert len(set(minutes)) == len(minutes), f"two jobs share a minute: {minutes}"


def test_all_jobs_share_the_same_hour_cadence(crontab_lines):
    hours = {line.split()[1] for line in crontab_lines}
    assert hours == {"*/4"}, f"expected a uniform 4-hourly cadence, got {hours}"


# --- Cross-file consistency ------------------------------------------------


def test_scheduled_sources_match_the_scrapers(source_by_script, scheduled_scripts):
    scheduled = {source_by_script[script] for script in scheduled_scripts}
    assert scheduled == set(common.SCHEDULED_SOURCES), (
        f"crontab schedules {sorted(scheduled)} but "
        f"SCHEDULED_SOURCES is {sorted(common.SCHEDULED_SOURCES)}"
    )


def test_entrypoint_startup_pass_matches_the_crontab(repo_root, scheduled_scripts):
    """A script in the crontab but not the startup pass would be stale for up
    to 4h after every deploy."""
    text = (repo_root / SCRAPER_DIR / "entrypoint.sh").read_text()
    match = re.search(r'SCRAPERS="([^"]+)"', text)
    assert match, "entrypoint.sh defines no SCRAPERS list"
    assert set(match.group(1).split()) == set(scheduled_scripts)


def test_compose_no_longer_runs_the_sleep_loop(repo_root):
    """Checks live config only — comments may legitimately mention the old
    loop to explain why it was replaced."""
    raw = (repo_root / "docker-compose.yml").read_text()
    active = "\n".join(
        line for line in raw.splitlines() if not line.strip().startswith("#")
    )
    assert "sleep 14400" not in active, "the sleep-loop scheduler is still present"
    assert "while true" not in active
    assert "entrypoint:" not in active, (
        "the compose entrypoint override should be gone; the image's own "
        "entrypoint now starts supercronic"
    )


def test_makefile_scrape_target_covers_every_scraper(repo_root, scheduled_scripts):
    """`make scrape` silently omitted the FRED scraper for two weeks after it
    was added, because the target predated it."""
    lines = (repo_root / "Makefile").read_text().splitlines()
    starts = [i for i, line in enumerate(lines) if line.startswith("scrape:")]
    assert starts, "Makefile has no scrape target"

    # Collect the recipe up to the next target. Cannot just scan to the first
    # column-0 line: the recipe contains ifdef/else/endif at column 0.
    body = []
    for line in lines[starts[0] + 1:]:
        if re.match(r"^[A-Za-z_][\w-]*:", line):
            break
        body.append(line)
    recipe = "\n".join(body)

    for script in scheduled_scripts:
        assert script in recipe, f"make scrape does not run {script}"


def test_dockerfile_pins_and_verifies_supercronic(repo_root):
    dockerfile = (repo_root / SCRAPER_DIR / "Dockerfile").read_text()

    version = re.search(r"SUPERCRONIC_VERSION=(v\d+\.\d+\.\d+)", dockerfile)
    assert version, "supercronic version must be pinned, not floating"

    checksums = re.findall(r"SUPERCRONIC_SHA256=([0-9a-f]{64})", dockerfile)
    assert len(checksums) >= 2, "expected a pinned sha256 per supported architecture"

    assert "sha256sum -c -" in dockerfile, "the download must be checksum-verified"
    assert "supercronic -test" in dockerfile, "the crontab should be validated at build time"


# --- Healthcheck -----------------------------------------------------------


@pytest.fixture
def state_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(common, "STATE_DIR", str(tmp_path))
    return tmp_path


def touch_marker(state_dir, source, age_seconds=0):
    path = state_dir / f"{source}.last"
    path.write_text("x")
    if age_seconds:
        stamp = time.time() - age_seconds
        os.utime(path, (stamp, stamp))
    return path


def test_healthcheck_passes_when_every_source_ran_recently(state_dir):
    for source in common.SCHEDULED_SOURCES:
        touch_marker(state_dir, source)
    assert healthcheck.stalled_sources(time.time()) == []


def test_healthcheck_reports_a_source_that_never_ran(state_dir):
    for source in common.SCHEDULED_SOURCES[1:]:
        touch_marker(state_dir, source)
    problems = healthcheck.stalled_sources(time.time())
    assert len(problems) == 1
    assert common.SCHEDULED_SOURCES[0] in problems[0]
    assert "never" in problems[0]


def test_healthcheck_reports_a_stalled_source(state_dir, monkeypatch):
    monkeypatch.setattr(healthcheck, "MAX_AGE_SECONDS", 5 * 3600)
    for source in common.SCHEDULED_SOURCES:
        touch_marker(state_dir, source)
    touch_marker(state_dir, "lng", age_seconds=9 * 3600)

    problems = healthcheck.stalled_sources(time.time())
    assert len(problems) == 1
    assert "lng" in problems[0] and "9.0h ago" in problems[0]


def test_healthcheck_window_allows_slack_on_the_four_hour_schedule():
    """A 4h schedule needs a window over 4h, or a slow run flaps the check."""
    assert healthcheck.DEFAULT_MAX_AGE_SECONDS > 4 * 3600


# --- Run markers -----------------------------------------------------------


def test_run_writes_a_marker_even_when_the_scrape_fails(state_dir, monkeypatch):
    """The marker answers "did the job run", not "did it succeed" — otherwise a
    persistently failing scraper would look like a stalled scheduler."""
    monkeypatch.setattr(common, "_write_heartbeat", lambda *a, **k: None)

    def failing():
        raise common.ParseError("upstream changed")

    with pytest.raises(SystemExit) as exc:
        common.run("demo", failing)

    assert exc.value.code == 1
    assert (state_dir / "demo.last").exists()


def test_marker_write_failure_does_not_break_the_run(monkeypatch):
    monkeypatch.setattr(common, "STATE_DIR", "/proc/nonexistent/readonly")
    monkeypatch.setattr(common, "_write_heartbeat", lambda *a, **k: None)

    with pytest.raises(SystemExit) as exc:
        common.run("demo", lambda: 3)

    assert exc.value.code == 0, "an unwritable state dir must not fail a good scrape"
