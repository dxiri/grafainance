#!/usr/bin/env python3
"""Container healthcheck: is supercronic still firing every scraper?

Reads the local marker files written by common.run() rather than querying
InfluxDB. That is a deliberate choice: a healthcheck that depended on InfluxDB
would mark the scheduler unhealthy whenever the *database* was down, which is a
different fault with a different fix. InfluxDB reachability is already covered
by the `scraper_run` heartbeat and its Grafana alerts.

So this answers exactly one question — are jobs still running on schedule —
and it stays truthful even while a scraper is failing, because a failing run
still updates its marker. Whether a run *succeeded* is the heartbeat's job.

Exit 0 = healthy. Exit 1 = at least one scraper has not run within the window.

Environment Variables:
    SCRAPER_HEALTH_MAX_AGE - seconds before a source is considered stalled
                             (default 18000 = 5h, one hour of slack on the
                             4-hourly schedule)
    SCRAPER_STATE_DIR      - where marker files live (default /app/state)
"""

import os
import sys
import time

import common

DEFAULT_MAX_AGE_SECONDS = 5 * 3600
MAX_AGE_SECONDS = int(
    os.environ.get("SCRAPER_HEALTH_MAX_AGE", str(DEFAULT_MAX_AGE_SECONDS))
)


def stalled_sources(now: float) -> list:
    problems = []
    for source in common.SCHEDULED_SOURCES:
        path = common.marker_path(source)
        try:
            age = now - os.path.getmtime(path)
        except OSError:
            problems.append(f"{source}: has never run")
            continue
        if age > MAX_AGE_SECONDS:
            problems.append(f"{source}: last ran {age / 3600:.1f}h ago")
    return problems


def main() -> None:
    problems = stalled_sources(time.time())
    if problems:
        print("UNHEALTHY: " + "; ".join(problems), file=sys.stderr)
        sys.exit(1)
    print(
        f"healthy: all {len(common.SCHEDULED_SOURCES)} scrapers ran within "
        f"{MAX_AGE_SECONDS / 3600:.1f}h"
    )
    sys.exit(0)


if __name__ == "__main__":
    main()
