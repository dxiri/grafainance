# Test fixtures

Captured upstream payloads so the test suite runs offline. Load them with the
`load_fixture` fixture from `tests/conftest.py`.

Expected contents once Phase 5 lands:

| File | Source | How to refresh |
| :--- | :--- | :--- |
| `fear_greed.json` | `https://production.dataviz.cnn.io/index/fearandgreed/graphdata` | `curl` with the headers from `scraper/fear_greed_scraper.py` |
| `aeco_current.json` | `https://www.gasalberta.com/actions/charts/default?id=aeco_ng_current` | `curl` |
| `aeco_prior.json` | same, `id=aeco_ng_prior` | `curl` |
| `lng_bundle.js` | the hashed `/assets/index-*.js` bundle from `https://lngpriceindex.com/` | run `scraper/lng_price_scraper.py` and save the bundle it discovers |

Keep these small — truncate the LNG bundle to the regions the regexes actually
match rather than committing the whole bundle.
