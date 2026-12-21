# Grafainance - Financial Market Intelligence Dashboards

A centralized, real-time financial monitoring suite built with Grafana, providing a holistic view of global market health, currency strength, and crypto asset performance.

![Grafana](https://img.shields.io/badge/Grafana-10.x-orange)
![InfluxDB](https://img.shields.io/badge/InfluxDB-2.x-blue)
![Docker](https://img.shields.io/badge/Docker-Compose-blue)
![License](https://img.shields.io/badge/License-MIT-green)

## Features

- **Market Overview Dashboard**: Fear & Greed Index, VIX, and major market indexes
- **Forex & Crypto Monitor**: Real-time candlestick charts for currency pairs and cryptocurrencies
- **Macro & Yield Curves**: US, German, and Japanese government bond yields with spread analysis
- **Inflation tracking**: Truflation real-time CPI indexes (US headline, core, trimmed-mean, UK, and a divergence vs. official CPI)
- **Zero-cost data sources**: Free tier APIs from Twelve Data and FRED
- **Automated sentiment tracking**: Fear & Greed Index scraper with InfluxDB storage
- **AECO natural gas prices**: Automated scraper from Gas Alberta's market data

## Quick Start

### Prerequisites

- Docker and Docker Compose installed
- API keys from:
  - [Twelve Data](https://twelvedata.com/pricing) (free tier: 800 requests/day)
  - [FRED](https://fred.stlouisfed.org/docs/api/api_key.html) (free, unlimited)

### 1. Clone and Configure

```bash
cd Grafainance

# Copy environment template
cp .env.example .env

# Edit .env with your API keys
nano .env  # or use your preferred editor
```

### 2. Set Your API Keys

Edit `.env` and fill in:

```bash
TWELVE_DATA_API_KEY=your_twelve_data_key_here
FRED_API_KEY=your_fred_key_here
INFLUXDB_TOKEN=your_secure_token_here  # Generate a random string
GF_SECURITY_ADMIN_PASSWORD=your_grafana_password
INFLUXDB_ADMIN_PASSWORD=your_influxdb_password
```

### 3. Start Services

```bash
# Start all services
docker-compose up -d

# Check status
docker-compose ps

# View logs
docker-compose logs -f grafana
```

### 4. Access Dashboards

Open your browser and navigate to:

- **Grafana**: http://localhost:3000
  - Username: `admin` (or value of `GF_SECURITY_ADMIN_USER`)
  - Password: Your configured password

The dashboards will be automatically provisioned in the "Financial Markets" folder.

## Architecture

```
┌─────────────────────────────────────────────────────────────────┐
│                         Grafana                                  │
│  ┌─────────────┐  ┌─────────────┐  ┌─────────────────────────┐  │
│  │ Market      │  │ Forex &     │  │ Macro & Yield           │  │
│  │ Overview    │  │ Crypto      │  │ Curves                  │  │
│  └──────┬──────┘  └──────┬──────┘  └───────────┬─────────────┘  │
│         │                │                      │                │
│  ┌──────┴────────────────┴──────────────────────┴─────────────┐ │
│  │                    Infinity Datasource                      │ │
│  └──────────────────────────┬───────────────────────────────┬─┘ │
│                             │                               │   │
│  ┌──────────────────────────┴───┐    ┌─────────────────────┴─┐ │
│  │         InfluxDB             │    │    External APIs      │ │
│  │    (Fear & Greed data)       │    │  (Twelve Data, FRED)  │ │
│  └──────────────────────────────┘    └───────────────────────┘ │
└─────────────────────────────────────────────────────────────────┘
           ▲
           │
┌──────────┴──────────┐
│  Fear & Greed       │
│  Scraper (Python)   │
│  (runs every 4hrs)  │
└─────────────────────┘
```

## Project Structure

```
Grafainance/
├── docker-compose.yml          # Container orchestration
├── .env.example                # Environment template
├── .env                        # Your configuration (git-ignored)
├── README.md                   # This file
├── Financial Grafana Dashboards PRD.md  # Product requirements
│
├── grafana/
│   └── provisioning/
│       ├── datasources/
│       │   └── datasources.yml # Datasource configurations
│       └── dashboards/
│           ├── dashboards.yml  # Dashboard provisioning config
│           ├── market-overview.json
│           ├── forex-crypto.json
│           └── macro-yields.json
│
└── scraper/
    ├── Dockerfile              # Scraper container
    ├── requirements.txt        # Python dependencies
    ├── fear_greed_scraper.py   # CNN Fear & Greed scraper
    └── aeco_scraper.py         # AECO natural gas price scraper
```

## Dashboards

### 1. Market Overview & Sentiment

The "cockpit" view for instant Risk On/Risk Off assessment.

| Panel | Data Source | Refresh |
|-------|-------------|---------|
| Fear & Greed Gauge | InfluxDB | 4 hours |
| VIX Time Series | FRED | Daily |
| S&P 500 (SPY) | Twelve Data | 60 min |
| Japan (EWJ) | Twelve Data | 60 min |
| MSCI World (URTH) | Twelve Data | 60 min |
| MSCI China (MCHI) | Twelve Data | 60 min |
| Gold (XAU/USD) | Twelve Data | 60 min |
| Silver (SLV ETF) | Twelve Data | 60 min |
| Copper (CPER ETF) | Twelve Data | 60 min |
| Natural Gas — Henry Hub | FRED | 1 hour |
| Natural Gas — AECO | InfluxDB (Gas Alberta scraper) | 4 hours |
| Natural Gas — Japan LNG | FRED | 1 hour |

### 2. Forex & Crypto Monitor

Currency and cryptocurrency tracking with candlestick charts.

| Panel | Data Source | Refresh |
|-------|-------------|---------|
| EUR/USD, USD/JPY, BTC/USD | Twelve Data | 15 min |
| GBP/USD, USD/CAD, ETH/USD | Twelve Data | 30 min |
| USD/CRC, XMR/USD | Twelve Data | 60 min |

### 3. Macro & Yield Curves

Bond market analysis and recession indicators.

| Panel | Data Source | Refresh |
|-------|-------------|---------|
| US Treasury Curve (2Y, 10Y, 30Y) | FRED | Daily |
| Global 10Y Benchmark (US, DE, JP) | FRED | Daily |
| 10Y-2Y Spread (Recession Indicator) | FRED | Daily |
| Truflation US headline / core / trimmed-mean inflation | FRED | Daily |
| Truflation UK headline inflation | FRED | Daily |
| Truflation vs. official US CPI (divergence) | FRED | Daily |

#### Inflation — Truflation real-time indexes

A daily, independent read on price pressure through Truflation's indexes (FRED
release 34), year-over-year percent change, not seasonally adjusted.

| Series | FRED ID | Good for |
|--------|---------|----------|
| US headline CPI | `TRUCPIUS` | What households actually feel — moves with energy, food and rent. The number wages and politics react to. |
| US core CPI | `TRUCPICUS` | Headline without food and energy — the trend the Fed watches when setting rates. |
| US trimmed-mean CPI | `TRUCPITRIMUS` | Drops the largest monthly price swings. Cross-check on core: when both agree, inflation is broad. |
| Divergence vs. official CPI | `TRUBLSDIV` | Truflation minus the official BLS print, in percentage points. Positive = Truflation sees inflation hotter than official data. |
| UK headline CPI | `TRUCPIUK` | Same-day read on UK price pressure, ahead of the ONS monthly release. |

> A single day is noise. Read the direction over weeks, not the last point.

The five series are mirrored into InfluxDB by the FRED scraper (alongside the
yields) and appear in the **Data Freshness** panel. They are deliberately in
`INFLATION_SERIES`, not `YIELD_SERIES`, so a 3% inflation print never trips
the 6.75% bond-yield alert.

## Alerting

Alert rules, contact points, and the notification policy tree are provisioned
from `grafana/provisioning/alerting/` and baked into the Grafana image. They
appear in Grafana under **Alerting → Alert rules** in the *Grafainance Alerts*
folder. Because they are file-provisioned they are read-only in the UI — edit
the YAML and restart Grafana to change them.

**Notifications are optional.** Rules always evaluate and fire visibly in the
Grafana UI. To also get pushed notifications, set `SLACK_WEBHOOK_URL` in `.env`
and restart. Without it, Grafana uses a placeholder URL so that provisioning
still succeeds — an empty URL would make Grafana reject the entire alerting
config and leave you with no alerts at all.

### What is monitored

| Rule | Fires when | Severity |
|------|-----------|----------|
| Scraper heartbeat missing | No `scraper_run` point from a source in 12h | critical |
| Scraper is failing | Latest run for a source reported failure | critical |
| Scraper parse error | An upstream response changed shape in the last 8h | critical |
| Fear & Greed data is stale | No new CNN reading in 12h | critical |
| AECO / JKM / TTF price is stale | No new observation in 96h | warning |
| VIX above 30 | Latest VIXCLS close > 30 | warning |
| Yield curve inverted | Latest 10Y-2Y spread < 0 | warning |
| Bond yield at or above 6.75% | Any monitored sovereign yield > 6.75% | critical |
| Bond yield approaching 6.75% | Any monitored sovereign yield > 6.5% | warning |

### Bond yield thresholds

Six sovereign yields are watched: the US 2Y, 10Y and 30Y Treasury constant
maturities, plus the Costa Rica, Germany and Japan 10Y government bonds. Each
breaching series raises its own alert instance, labelled with its `series_id`,
so you can tell which curve moved.

The two thresholds are nested rather than exclusive — a genuine breach fires
both the warning and the critical. That is deliberate: it leaves no gap at
exactly 6.75%, and the critical is the actionable one.

To change the level, edit the two `params` values in the `yield-thresholds`
group of `grafana/provisioning/alerting/rules.yml`, keeping them 0.25 apart.
To change which yields are watched, edit `YIELD_SERIES` in
`scraper/fred_series_scraper.py`. Both are covered by `tests/test_alerting.py`,
which fails if the threshold, the Flux filter, the notification text, and the
scraper's series list drift out of sync.

Apply either change with `make up` — provisioning files are baked into the
Grafana image, so a plain restart will not pick them up.

Two different kinds of staleness are tracked deliberately. *Heartbeat* age
answers "is the scraper still running", and is unaffected by weekends because
the scraper runs every 4 hours regardless. *Observation* age answers "did the
source publish anything new", so the gas benchmarks use a 96-hour threshold to
survive a Friday-to-Tuesday gap without false alarms.

Each scraper writes a `scraper_run` heartbeat on every run — success or
failure — tagged with `source` and a `status` of `ok`, `fetch_error`,
`parse_error`, or `write_error`. `parse_error` is called out separately
because it means an upstream format changed and the scraper needs a code fix,
which is a different response than a transient network failure.

Every dashboard panel also shows explanatory text instead of a blank panel when
a query returns nothing, and the Market Overview and Macro & Yields dashboards
each carry a **Data Freshness** panel showing hours since the last stored
observation per source.

### Alert thresholds and the bucket name

Grafana does not interpolate environment variables inside alert rule query
models, so the InfluxDB bucket name is hardcoded in every Flux query in
`rules.yml`. If you change `INFLUXDB_BUCKET`, change it there too —
`tests/test_alerting.py` fails if the two drift apart.

## API Rate Limits

The configuration is optimized for Twelve Data's free tier:
- **8 API credits per minute**
- **8 WebSocket credits**
- **800 API credits per day**

| Dashboard | API Calls | Refresh | Daily Requests |
|-----------|-----------|---------|----------------|
| Market Overview | 8 Twelve Data + 2 FRED panels | 1 hour | 192 (TD) |
| Forex & Crypto | 8 panels | 1 hour | 192 (TD) |
| Macro & Yields | 15 FRED panels | 1 hour | 0 (TD) |
| **Total Twelve Data** | | | **384** |

FRED API calls are unlimited and free. AECO data is scraped every 4 hours (2 requests/run to gasalberta.com).

Buffer: 416 Twelve Data requests (52%) for manual refreshes or additional symbols.

**Note**: Each dashboard makes exactly 8 API calls per refresh, matching the per-minute limit. Avoid manually refreshing both dashboards simultaneously.

## Configuration

### Environment Variables

| Variable | Description | Default |
|----------|-------------|---------|
| `TWELVE_DATA_API_KEY` | Twelve Data API key | (required) |
| `FRED_API_KEY` | FRED API key | (required) |
| `INFLUXDB_TOKEN` | InfluxDB authentication token | (required) |
| `INFLUXDB_ORG` | InfluxDB organization | `grafainance` |
| `INFLUXDB_BUCKET` | InfluxDB bucket name | `market_sentiment` |
| `INFLUXDB_ADMIN_USER` | InfluxDB admin username | `admin` |
| `INFLUXDB_ADMIN_PASSWORD` | InfluxDB admin password | (required) |
| `GF_SECURITY_ADMIN_USER` | Grafana admin username | `admin` |
| `GF_SECURITY_ADMIN_PASSWORD` | Grafana admin password | (required) |

### Customizing Refresh Rates

Edit the dashboard JSON files in `grafana/provisioning/dashboards/` to adjust:

- Panel refresh intervals (in the `refresh` field)
- API query parameters (in the `url` field of each target)

## Operations

### Viewing Logs

```bash
# All services
docker-compose logs -f

# Specific service
docker-compose logs -f grafana
docker-compose logs -f scraper-cron
```

### Restarting Services

```bash
# Restart all
docker-compose restart

# Restart specific service
docker-compose restart grafana
```

### Updating Dashboards

After modifying dashboard JSON files:

```bash
# Grafana will auto-reload provisioned dashboards
# Or force restart:
docker-compose restart grafana
```

### Scraper scheduling

Scrapers are scheduled by [supercronic](https://github.com/aptible/supercronic)
inside the `scraper-cron` container, driven by `scraper/crontab`. All four run
every 4 hours, staggered by minute so they do not contend for InfluxDB, the
api-proxy, or the upstream APIs:

| Minute | Scraper |
|--------|---------|
| :07 | Fear & Greed |
| :13 | FRED series |
| :23 | AECO |
| :41 | LNG (JKM + TTF) |

On container start, one pass of all four runs immediately so a deploy does not
leave the dashboards stale until the next slot. Set `RUN_ON_START=false` in
`.env` to skip it.

The container exposes a healthcheck that fails if any scraper has not run in
5 hours, so `docker compose ps` shows a stalled scheduler. Note it reports
health only — Docker does not auto-restart on an unhealthy check.

To change the schedule, edit `scraper/crontab` and run `make up`. The crontab
is validated at image build time, so a syntax error fails the build rather than
the deploy.

### Running a scraper manually

```bash
# All four, now
make scrape

# Just one
make scrape SCRAPER=aeco        # or fear_greed, lng_price, fred_series

# Equivalent raw form
docker exec grafainance-scraper-cron python aeco_scraper.py
```

### Stopping Services

```bash
# Stop all (preserves data)
docker-compose stop

# Stop and remove containers (preserves volumes)
docker-compose down

# Stop and remove everything including data
docker-compose down -v
```

### Backup

```bash
# Backup InfluxDB data
docker-compose exec influxdb influx backup /tmp/backup
docker cp grafainance-influxdb:/tmp/backup ./backups/

# Backup Grafana data
docker cp grafainance-grafana:/var/lib/grafana ./backups/grafana/
```

## Troubleshooting

### Dashboards Not Loading

1. Check Grafana logs: `docker-compose logs grafana`
2. Verify API keys are set in `.env`
3. Test API endpoints manually:
   ```bash
   # Test Twelve Data
   curl "https://api.twelvedata.com/time_series?symbol=EUR/USD&interval=1h&outputsize=1&apikey=YOUR_KEY"
   
   # Test FRED
   curl "https://api.stlouisfed.org/fred/series/observations?series_id=VIXCLS&api_key=YOUR_KEY&file_type=json&limit=1"
   ```

### Fear & Greed Not Updating

1. Check scraper logs: `docker-compose logs scraper-cron`
2. Verify InfluxDB is healthy: `docker-compose ps`
3. Run scraper manually: `docker-compose run --rm scraper`

### Rate Limit Errors

If you see 429 errors from Twelve Data:
1. Increase refresh intervals in dashboard JSON
2. Reduce `outputsize` parameters
3. Consider upgrading to a paid tier

### InfluxDB Connection Issues

1. Wait for InfluxDB to be healthy (check with `docker-compose ps`)
2. Verify token matches between `.env` and Grafana datasource
3. Test connection:
   ```bash
   docker-compose exec influxdb influx ping
   ```

## Security Considerations

- **API Keys**: Never commit `.env` to version control
- **Network**: InfluxDB is only accessible within the Docker network
- **Passwords**: Use strong, unique passwords for Grafana and InfluxDB
- **Access**: Consider adding a reverse proxy (nginx/traefik) with HTTPS for production

## Upgrading

### Grafana

```bash
# Update version in docker-compose.yml
# image: grafana/grafana:10.x.x

docker-compose pull grafana
docker-compose up -d grafana
```

### InfluxDB

```bash
# Backup first!
docker-compose exec influxdb influx backup /tmp/backup

# Update version in docker-compose.yml
docker-compose pull influxdb
docker-compose up -d influxdb
```

## Contributing

1. Fork the repository
2. Create a feature branch
3. Make your changes
4. Test with `docker-compose up`
5. Submit a pull request

## License

MIT License - See LICENSE file for details.

## Acknowledgments

- [Grafana](https://grafana.com/) - Dashboard platform
- [Twelve Data](https://twelvedata.com/) - Market data API
- [FRED](https://fred.stlouisfed.org/) - Federal Reserve Economic Data
- [Infinity Datasource](https://github.com/grafana/grafana-infinity-datasource) - REST API plugin
