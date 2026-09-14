# Test fixtures

Captured upstream payloads so the test suite runs offline. Load them with the
`load_fixture` fixture from `tests/conftest.py`.

Expected contents once Phase 5 lands:

| File | Source | How to refresh |
| :--- | :--- | :--- |
| `fear_greed.json` | `https://production.dataviz.cnn.io/index/fearandgreed/graphdata` | `curl` with the headers from `scraper/fear_greed_scraper.py` |
| `aeco_current.json` | `https://www.gasalberta.com/actions/charts/default?id=aeco_ng_current` | `curl` |
| `aeco_prior.json` | same, `id=aeco_ng_prior` | `curl` |
| `lng_assessments.json` | Supabase table `lng_price_assessments` (see `scraper/lng_price_scraper.py`) | `curl` the URL from `lng_price_scraper.build_url()` |

Keep these small — a couple of weeks of rows is plenty.

The LNG scraper no longer parses the site's JS bundle, so no `lng_bundle.js`
fixture is needed. Its parser tests build rows inline instead, which is
cheaper than a fixture and lets them cover the upstream quirks directly (the
mislabelled `unit` column, missing benchmarks, implausible prices).
