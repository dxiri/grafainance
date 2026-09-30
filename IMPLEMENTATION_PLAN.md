# Grafainance — Improvements Implementation Plan

Derived from `improvements.txt`, grounded in the current code. Ordered by the
priority list at the bottom of that file, with each item tied to the specific
files it touches.

**Sequencing rationale:** Phase 1 comes first because you currently have no way
to know when a scraper breaks — every later phase is safer once failures are
visible. Phase 2 (shared library + scheduler) is a prerequisite for the
heartbeat writes that Phase 1's alerts depend on, so the two are built together
and Phase 1 ships when both are in place.

---

## Phase 0 — Groundwork — ✅ DONE

Enables everything after it. No behaviour change.

| Task | Files |
| :--- | :--- |
| ✅ `Makefile` task runner | `Makefile` |
| ✅ pytest scaffolding with shared fixtures | `pytest.ini`, `tests/conftest.py`, `tests/fixtures/` |
| ✅ Exact dependency pins via `uv pip compile` | `scraper/requirements.{in,txt}`, `requirements-dev.{in,txt}` |
| ✅ Python cache cleanup | `scraper/__pycache__/` removed, `.gitignore` |

The `.in` files are the human-editable sources; the `.txt` files are generated
locks, regenerated with `make lock`. `requirements-dev.in` includes the scraper
runtime deps so tests can import the scraper modules.

`tests/test_repo_layout.py` holds six checks that guard the scaffolding itself
(dependencies are `==`-pinned, dashboards parse, `id`/`version`/`uid` are
provisioning-ready, no API-key parameter appears in any dashboard URL), so
`make test` is meaningful before the Phase 5 parser tests exist.

**Deviations from the original Phase 0 sketch:**

- `__pycache__/` was already in `.gitignore:33` and never tracked by git, so
  this was only a local directory removal.
- `fmt-dashboards` became `check-dashboards` (validate only). Canonical
  rewriting would reformat all 4,689 lines of dashboard JSON, which is a
  Phase 7 decision, not a Phase 0 side effect.
- Added targets not in the sketch: `lock`, `venv`, `scrape`, `ps`, `restart`,
  `logs-grafana`, `logs-proxy`, `clean`.
- `make backup` is implemented inline (proper `influx backup` plus a tar of the
  Grafana volume, keyed off the `container_name`s in `docker-compose.yml`).
  Phase 6 moves this into `scripts/backup.sh` and schedules it.

**Blocks a Phase 6 item:** `.gitignore:14` ignores `docker-compose.override.yml`
— the exact filename Phase 6 proposed committing for local development. Either
un-ignore it (it would hold no secrets) or name the committed file
`docker-compose.local.yml` and invoke it with `-f`. Decide when Phase 6 starts.

---

## Phase 1 — Observability & alerting — ✅ DONE

Files: `scraper/common.py`, `scraper/fred_series_scraper.py`,
`grafana/provisioning/alerting/{rules,contact-points,notification-policies}.yml`,
`tests/test_alerting.py`, `tests/test_scraper_common.py`.

**Deviations from the plan, and why:**

- **Staleness was redesigned.** The original 12h/36h thresholds would have
  false-fired every single weekend: AECO and the LNG benchmarks only publish on
  business days, so a Friday close is already 72h old by Monday noon. The
  shipped design separates *heartbeat age* (is the scraper running? weekend-safe
  at 12h, since it runs every 4h regardless) from *observation age* (did the
  source publish? 96h for business-day sources, which survives a long weekend).
- **No FRED observation-staleness rule.** GDPNOW is revised only a few times a
  quarter, so any observation-age threshold covering it would be useless. The
  `fred_series` heartbeat covers whether the scraper works.
- **`forex-crypto.json` gets no Data Freshness panel.** Every panel there reads
  Twelve Data live, so there is no stored observation to measure age against.
  It got the `noValue` graceful-degradation text only.
- **Part of Phase 2's `common.py` came forward.** The heartbeat needs an
  InfluxDB write path and the new FRED scraper needs retrying HTTP, so
  `common.py` shipped with `write_points`, `http_get`, and `run`. What remains
  for Phase 2 is migrating the three original scrapers' bespoke fetch functions
  onto `http_get`, plus the scheduler swap.
- **Two bugs fixed early** (listed under Phase 2, but their functions were being
  rewritten anyway): the unguarded `e["JKM"]` KeyError in the LNG scraper and
  the deprecated `datetime.utcnow()` in the Fear & Greed scraper.
- **The bucket name is hardcoded in `rules.yml`.** Grafana does not interpolate
  environment variables inside alert rule `data.model`, so `${INFLUX_BUCKET}`
  would be passed to InfluxDB literally and every rule would silently never
  fire. `tests/test_alerting.py` asserts the literal matches `.env.example`.
- **Slack webhook defaults to a placeholder URL.** An empty `url` makes Grafana
  reject the whole alerting provisioning file, which would leave the project
  with no alerts at all. With the placeholder, rules evaluate and fire in the UI
  and only the outbound notification fails.
- **`scraper-cron` now waits on `api-proxy: service_healthy`**, not
  `service_started`, so the FRED scraper's first call does not race the proxy
  boot and raise a spurious `fetch_error` on every deploy.

**Not yet verified — needs a real deploy.** Docker was not running locally, so
the Flux queries in `rules.yml` have never been executed and Grafana has never
parsed the alerting provisioning. The 10 structural tests in
`tests/test_alerting.py` catch schema and wiring mistakes, but not a Flux syntax
error. On first deploy, check `docker compose logs grafana | grep -i provision`
and confirm nine rules appear under Alerting → Alert rules.

### Original plan (for reference)

### 1.1 Scraper heartbeats

Nothing currently records that a scrape happened. Add a `scraper_run`
measurement written by every scraper on every run, success or failure:

```
measurement: scraper_run
tags:        source=fear_greed|aeco|lng, status=ok|fetch_error|parse_error|write_error
fields:      success=0|1, duration_seconds=<float>, points_written=<int>
time:        run start (UTC, not truncated)
```

Separating `fetch_error` from `parse_error` matters most for the LNG scraper:
a parse error means the upstream bundle changed and the regexes need updating,
which is a different response than a transient network failure.

Implemented once in `scraper/common.py` (Phase 2) and called from all three
scrapers' `main()`.

### 1.2 Move alert-relevant FRED series into InfluxDB

**Design decision worth flagging:** the VIX and 10Y-2Y panels read FRED live
through the Infinity datasource (`market-overview.json`, `macro-yields.json`).
Alerting directly on an Infinity query is possible but fragile — every rule
evaluation burns FRED quota and a proxy hiccup produces a false alert.

Instead add a fourth scraper, `scraper/fred_series_scraper.py`, that pulls
`VIXCLS`, `T10Y2Y`, `DGS10`, `DGS2`, `DGS30` and `GDPNOW` through the existing
api-proxy and writes them to InfluxDB. This gives three things at once:

- a stable, cheap target for alert rules,
- the PRD §4.2 "FRED → cached last-known-good value" fallback, for free,
- panels that keep rendering when FRED is down (switch the stat panels to read
  Influx, keep the long-history timeseries on Infinity).

### 1.3 Provisioned alert rules

New directory `grafana/provisioning/alerting/`, copied into the image the same
way datasources are (`grafana/Dockerfile:7-8`):

- `contact-points.yml` — Slack webhook and/or SMTP, wired to the already-stubbed
  `SLACK_WEBHOOK_URL` / `SMTP_*` vars in `.env.example:27-31`.
- `notification-policies.yml` — route by `severity` label; critical → immediate,
  warning → 6h repeat.
- `rules.yml`:

| Rule | Condition | Severity |
| :--- | :--- | :--- |
| Fear & Greed stale | no `fear_greed` point in 12h | critical |
| AECO stale | no `aeco_price` point in 36h (allows for weekends) | warning |
| JKM/TTF stale | no `jkm_price`/`ttf_price` point in 36h | warning |
| Scraper failing | `last(success) == 0` for any `source` | critical |
| Scraper parse error | `status == "parse_error"` in last 8h | critical |
| VIX elevated | `last(VIXCLS) > 30` | warning |
| Yield curve inverted | `last(T10Y2Y) < 0` | warning |

Thresholds go in one place at the top of `rules.yml` so they're tunable without
hunting through the file.

### 1.4 Stale-data indicators on panels (PRD acceptance criterion)

For each data-backed panel, add a Grafana **value mapping + threshold on data
age**: a hidden query returning `now() - last_timestamp`, surfaced as a panel
`description` and a red threshold on the stat panels. Cheapest correct version:
add one `stat` panel per dashboard titled "Data Freshness" showing age per
source, plus per-panel `noValue: "No data — check scraper"` text so timeouts
degrade gracefully instead of rendering blank (PRD line 67).

**Deliverable check (run this after the next deploy):** stop the scraper
container with `docker compose stop scraper-cron`, wait for the heartbeat rule's
12h window, and confirm the *Scraper heartbeat missing* alert fires and the Data
Freshness panel goes red. For a faster check, temporarily lower the threshold in
the `gf-scraper-heartbeat-missing` rule from 12 to 0.

---

## Phase 2 — Shared scraper library + real scheduler — 🟡 SCHEDULER DONE

**2.2 (scheduler) is done.** The sleep-loop is gone, replaced by supercronic
v0.2.49 driving `scraper/crontab`. Files: `scraper/{crontab,entrypoint.sh,
healthcheck.py,Dockerfile}`, `docker-compose.yml`, `tests/test_scheduler.py`.

Deviations from the sketch:

- **The healthcheck reads local run markers, not the InfluxDB heartbeat.** A
  healthcheck that queried InfluxDB would report the *scheduler* unhealthy
  whenever the *database* was down — a different fault with a different fix,
  and one the `scraper_run` alerts already cover. `common.run()` now touches
  `/app/state/<source>.last` on every run, success or failure, and
  `healthcheck.py` fails if any source has not run in 5h. Writing the marker on
  failure too is deliberate: it answers "is the job still firing", which is not
  the same question as "did it succeed".
- **The crontab is validated at image build time** via `RUN supercronic -test`,
  so a syntax error fails the build rather than the deploy.
- **supercronic is pinned by SHA256**, computed from binaries whose upstream
  SHA1 sums were verified first, with per-architecture checksums for amd64 and
  arm64.
- **`make scrape` was silently missing the FRED scraper** — the target predated
  it by two weeks. Fixed, with a test that now enforces coverage.

**Still open — 2.1 fetch migration (~half a day).** `aeco_scraper.py` and
`fear_greed_scraper.py` still carry their own retry-with-backoff loops around
`requests.get`; `common.http_get` already exists and the other two scrapers use
it. Low risk, and worth doing next time those files are touched.

**Not yet verified — needs a deploy.** Docker is not available locally, so the
image has never been built. Unverified: the `apt-get`/`curl` download layer, the
checksum gate, and `supercronic -test` running as the non-root `scraper` user.
The two supercronic flags used (`-passthrough-logs`, `-test`) were confirmed
present in the pinned binary. After deploy, check `docker compose ps` shows
`scraper-cron` as healthy and the log shows the startup pass followed by
supercronic taking over.

### Original plan (for reference)

### 2.1 `scraper/common.py`

The three scrapers duplicate the same two blocks:

- retry-with-backoff HTTP GET — `aeco_scraper.py:81-104`, `lng_price_scraper.py:110-126`, `fear_greed_scraper.py:63-103`
- InfluxDB connect / health-check / write — `aeco_scraper.py:177-213`, `lng_price_scraper.py:274-302`, `fear_greed_scraper.py:106-164`

Extract to:

```python
# scraper/common.py
CONFIG            # INFLUX_URL/TOKEN/ORG/BUCKET, MAX_RETRIES, RETRY_BASE_DELAY
get_logger(name)
http_get(url, *, headers, timeout) -> Response | None   # retries + backoff
write_points(points) -> bool                            # health check + write
run(name, fn)                                           # heartbeat wrapper + exit code
```

`run()` is what makes Phase 1 work: it times the scrape, catches exceptions,
classifies them into the `status` tag, writes the `scraper_run` heartbeat, and
exits non-zero on failure. Each scraper's `main()` becomes a thin function
passed to `run()`.

Small fixes to fold in while touching these files:

- `fear_greed_scraper.py:79` — `datetime.utcnow()` is deprecated in 3.12+; use
  `datetime.now(timezone.utc)`.
- `lng_price_scraper.py:331` — logs `e["JKM"]` / `e["TTF"]` unguarded, so a chart
  entry missing either key raises `KeyError` and kills an otherwise-good run.
  Use `.get()` with a placeholder.

### 2.2 Replace the sleep-loop scheduler

`docker-compose.yml:138-152` runs an inline `while true; sleep 14400` loop. Its
problems: the interval drifts by however long the scrapers take, a container
restart resets the phase to "now", all three run back-to-back with no jitter,
and a failing scraper is indistinguishable from a healthy one.

Replace with **supercronic** (chosen over ofelia because it needs no Docker
socket access, and over systemd-in-container because it stays a single small
static binary):

- `scraper/crontab` — staggered entries, e.g. Fear & Greed at `7 */4 * * *`,
  AECO at `23 */4 * * *`, LNG at `41 */4 * * *`, FRED series at `13 */4 * * *`.
  Staggering is the jitter substitute and keeps four scrapers off the same
  InfluxDB write instant.
- `scraper/Dockerfile` — download supercronic, `COPY crontab`, `CMD ["supercronic", "/app/crontab"]`.
- `docker-compose.yml` — drop the `entrypoint`/`command` override entirely; add a
  `healthcheck` that reads the newest `scraper_run` heartbeat so Docker itself
  knows the service is unhealthy.

Keep a `RUN_ON_START=true` env flag that fires one immediate pass on boot, since
the current loop does that and you'd otherwise wait up to 4h after a deploy.

---

## Phase 3 — API proxy hardening (2 days)

`api-proxy/proxy.py` is a single-threaded `HTTPServer` (line 111). Every
dashboard load issues ~15 concurrent Infinity requests that are currently
serialised behind a 30s upstream timeout each.

### 3.1 Rewrite on FastAPI + uvicorn

New `api-proxy/requirements.txt` (pinned), rewritten `proxy.py`, updated
`Dockerfile` to `pip install` before dropping to `USER nobody`. Preserve the two
existing behaviours exactly: client-supplied API keys are stripped before
injection (`proxy.py:67`) and keys are redacted from logs (`proxy.py:96-102`).

Use `httpx.AsyncClient` with a shared connection pool rather than one
connection per request.

### 3.2 Response caching

TTL cache keyed on the normalised upstream URL *after* key injection but with
the key excluded from the cache key:

| Route | TTL | Rationale |
| :--- | :--- | :--- |
| `/fred/*` daily series | 1h | FRED updates once daily |
| `/twelvedata/*` `interval=1day` | 15m | daily candles |
| `/twelvedata/*` `interval=1h` | 5m | hourly candles |

In-process `cachetools.TTLCache` is sufficient — a single proxy replica, and a
cold cache after restart costs one round of upstream calls. This directly
protects the Twelve Data free-tier quota (8 req/min) that 9 candlestick panels
on `forex-crypto.json` can blow through on a single dashboard load.

### 3.3 Allow-listing and validation

Today any process on the `grafainance` Docker network can send arbitrary paths
upstream carrying your API key. Add:

- path allow-list: `/twelvedata/time_series`, `/fred/fred/series/observations`
- `symbol` allow-list and `series_id` allow-list, sourced from a small
  `allowlist.py` generated from what the dashboards actually request
- reject unknown query params rather than forwarding them

Return `400` with a clear message on rejection so a new panel fails loudly
during development instead of silently leaking quota.

### 3.4 Metrics

Add `/metrics` in Prometheus text format: request count and latency histogram
per route, cache hit/miss, upstream error count by status. Two ways to surface
it in Grafana — either scrape it with the Infinity datasource (no new
container) or have the proxy push counters to InfluxDB every 60s. **Recommend
the Influx push**: it gives you history and reuses the alerting path from
Phase 1 rather than adding Prometheus to the stack.

---

## Phase 4 — LNG scraper resilience — ✅ RESOLVED (differently than planned)

This phase planned to harden the JS-bundle regex scraping. Events overtook it:
on 2026-09-14 the Phase 1 alerts fired with `parse_error`, and investigation
showed lngpriceindex.com had moved its prices from build-time literals to
runtime Supabase queries. The values are **no longer in the bundle at all**, so
no amount of regex hardening could have worked.

The scraper now queries the site's public Supabase REST table
(`lng_price_assessments`) directly, using the same publishable anon key the site
ships to every visitor's browser. This is strictly better than the planned
hardening: typed dated rows instead of bundler output, a few KB instead of
1.2 MB, and no dependency on build formatting. It is the "official or more
stable API if one appears" option the original plan preferred.

The planned defences that carried over in spirit:

- **Plausibility guard** — prices outside 0.5–100 USD/MMBtu are rejected rather
  than written, covering the "parsed the wrong number" failure mode.
- **Required-benchmark check** — if rows return but JKM or TTF is absent, that
  is a `parse_error`, not a quiet partial write.
- **`unit` is deliberately ignored.** The column is unreliable free text: it has
  been observed as `USD/MMBtu`, `MMBtu`, and once `EUR/MWh` on a row whose price
  was plainly still USD/MMBtu (the genuine native quote lives in
  `native_price`). Converting based on `unit` would have injected a ~3x spike.

Dropped as no longer applicable: per-regex failure telemetry, alternate regex
lists, bundle failure artifacts, and the Playwright escalation path.

**Residual risk:** if the anon key is rotated the request returns 401, which
surfaces as a `fetch_error` heartbeat and an alert. Both the key and the project
URL are env-overridable (`LNG_SUPABASE_ANON_KEY`, `LNG_SUPABASE_URL`) so the fix
is a config change, not a code change.

---

## Phase 5 — Tests (1–2 days)

No tests exist. Target the pure functions, which is where the real risk lives.
Capture real upstream payloads once into `tests/fixtures/` so tests run offline.

| Test | Target |
| :--- | :--- |
| `test_aeco.py` | `rows_to_points` — null `daily_price` skipped, out-of-range day skipped, 12:00 UTC pinning, Feb/leap-year `monthrange` boundary |
| `test_aeco.py` | `determine_months` — January → prior year December rollover |
| ✅ `test_scraper_common.py` | LNG Supabase parser — `unit` ignored, implausible prices rejected, HH/NBP skipped, missing benchmark raises, noon-UTC pinning |
| ✅ `test_scraper_common.py` | retention handling — date-bounded FRED URL, out-of-retention observations dropped |
| `test_fear_greed.py` | response parsing, timestamp truncation, malformed-timestamp fallback |
| `test_proxy.py` | key injection, **client-supplied key stripped**, unknown route → 404, allow-list rejection, cache hit returns without upstream call |
| `test_dashboards.py` | every dashboard JSON parses, `id` is null, `version` is 1, no string matching the API-key shape appears anywhere |

Wire into CI as a job that gates deploy (Phase 6).

---

## Phase 6 — Operations & deployment (2 days)

| Task | Files | Detail |
| :--- | :--- | :--- |
| Un-hardcode the domain | `docker-compose.yml:25-26` | `GF_SERVER_ROOT_URL=${PUBLIC_URL:-http://localhost:3000}`, `GF_SERVER_DOMAIN=${PUBLIC_DOMAIN:-localhost}`; add both to `.env.example` |
| Local dev without the external network | `docker-compose.override.yml` (new) | The `reverse-proxy` external network (`:181-182`) must exist before `up` works at all. An override that drops it and publishes `127.0.0.1:3000:3000` makes clone-and-run work |
| Pin the Infinity plugin version | `docker-compose.yml:32` | `GF_INSTALL_PLUGINS=yesoreyeram-infinity-datasource 3.4.1` — currently unpinned, so a rebuild can pull a breaking plugin release |
| Datasources non-editable in prod | `datasources.yml:31,38` | `editable: ${GF_DATASOURCES_EDITABLE:-false}` |
| CI: test before deploy | `.github/workflows/deploy.yml` | Add a `test` job running pytest; `deploy` gets `needs: test` |
| CI: smoke test after deploy | `.github/workflows/deploy.yml:21` | After `docker compose up -d --build`, poll Grafana `/api/health` and api-proxy `/health` for up to 90s, and assert InfluxDB has a `scraper_run` point newer than the deploy. Fail the job loudly — right now a broken build deploys silently |
| Automated backups | `scripts/backup.sh` + host cron or a compose `backup` service | `influx backup` to a dated dir + `tar` of the Grafana volume, 14-day retention. PRD §8 calls for weekly; nightly is cheap at this data volume |

Staging environment: worth it only once the above is in place. Recommend
deferring — a smoke test that can fail the deploy covers most of the risk at a
fraction of the cost.

---

## Phase 7 — Dashboard maintainability (2–3 days)

4,689 lines of JSON across three files, effectively unreviewable in a diff.

**Do not** jump straight to a generator. Two cheaper steps first:

1. **Normalise on write.** Extend `export_dashboard.py` to emit canonical JSON
   (sorted keys, indent 2, `id: null`, `version: 1`, stripped `__inputs`/
   `__requires`) and add `make fmt-dashboards` + a CI check that the committed
   files are already canonical. This alone kills most diff noise, which is
   reordering and version churn rather than real change.
2. **Extract the repetition that actually hurts.** The 9 candlestick panels in
   `forex-crypto.json` are the same panel with a different `symbol`, and the
   FRED stat panels in `macro-yields.json` differ only by `series_id`. A ~150-line
   `tools/build_dashboards.py` that expands a YAML spec into those repeated
   panels covers most of the volume without committing to a full
   dashboard-as-code framework.

Only consider grafanalib/Foundation SDK if the YAML generator starts fighting
you.

Also in this phase — documentation, which is currently drifted:

- `README.md:77-101` architecture diagram omits the api-proxy, the AECO and LNG
  scrapers, and the reverse-proxy network. Redraw it.
- `export_dashboard.py` and `grafana/provisioning/tools/mask_dashboard.py` are
  undocumented. Add a "Dev tooling" README section. Note that `mask_dashboard.py`
  is a leftover from the pre-proxy era when keys lived in dashboard URLs — check
  whether it still earns its place before documenting it rather than deleting it.
- Document the exact Grafana and Infinity plugin versions expected, matching the
  pin added in Phase 6.

---

## Phase 8 — Remaining PRD gaps (scope separately)

These are product features rather than hardening, and each deserves its own
decision:

- **System Health dashboard** (a fourth dashboard) — last scrape time per source,
  proxy request counts and latency, cache hit rate, InfluxDB write success. Once
  Phases 1 and 3 land, all the data already exists; this is assembly only. Highest
  value of the four, recommend doing it immediately after Phase 3.
- **News sentiment panel** (PRD Phase 2 deliverable, absent) — needs a source
  decision first; no free tier is obviously right.
- **Mobile/tablet responsiveness + accessibility audit** (PRD §6, 768px+) — the
  PRD explicitly requires non-colour cues for Risk-On/Risk-Off, which today is
  colour-only. Concretely: add icons or text to the threshold mappings.
- **yfinance fallback** (PRD §4.2, "3 consecutive failures") — partially addressed
  by the Phase 1 FRED-to-Influx cache; a true Twelve Data fallback is a separate
  scraper and a bigger lift.
- **Costa Rica / USD/CRC expansion** — present but minimal; needs your input on
  whether it's still a priority.

---

## Summary of sequencing

| Phase | Effort | Unblocks |
| :--- | :--- | :--- |
| 0 — Groundwork ✅ | done | everything |
| 1 — Observability & alerting ✅ | done | knowing anything is broken |
| 2 — Shared lib + scheduler 🟡 | ~0.5d remaining | scheduler done; 2.1 fetch migration open |
| 3 — Proxy hardening | 2d | System Health dashboard |
| 4 — LNG resilience ✅ | done | — |
| 5 — Tests | 1–2d | CI gating in Phase 6 |
| 6 — Ops & deploy | 2d | safe iteration |
| 7 — Dashboard maintainability | 2–3d | — |
| 8 — PRD gaps | scope separately | — |

Roughly 12–16 working days end to end. Phases 1+2 together are the single
highest-value chunk and are worth doing even if nothing else gets picked up.
