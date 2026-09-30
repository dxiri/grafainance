#!/bin/sh
# Container entrypoint: optionally run every scraper once, then hand off to
# supercronic for scheduled runs.
#
# The startup pass exists because the crontab's first slot can be up to four
# hours away. Without it, a deploy would leave the dashboards stale for the
# rest of the interval — the old sleep-loop ran immediately on boot and that
# behaviour is worth keeping.

set -u

SCRAPERS="fear_greed_scraper.py fred_series_scraper.py aeco_scraper.py lng_price_scraper.py"

if [ "${RUN_ON_START:-true}" = "true" ]; then
    echo "[entrypoint] RUN_ON_START=true - running one pass before scheduling"
    for scraper in ${SCRAPERS}; do
        echo "[entrypoint] running ${scraper}"
        if ! python "/app/${scraper}"; then
            # Deliberately non-fatal. One broken source must not stop the
            # scheduler from starting, and the failure is already recorded as a
            # scraper_run heartbeat that raises a Grafana alert.
            echo "[entrypoint] WARNING: ${scraper} failed on the startup pass"
        fi
    done
    echo "[entrypoint] startup pass complete"
else
    echo "[entrypoint] RUN_ON_START=${RUN_ON_START:-} - skipping startup pass"
fi

# -passthrough-logs keeps the scrapers' own log formatting intact instead of
# re-wrapping every line in supercronic's structured output.
echo "[entrypoint] starting supercronic with /app/crontab"
exec supercronic -passthrough-logs /app/crontab
