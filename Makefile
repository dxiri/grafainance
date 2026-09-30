# Grafainance task runner.
# Run `make` or `make help` for the list of targets.

SHELL := /bin/bash
.DEFAULT_GOAL := help

COMPOSE  := docker compose
INFLUX_C := grafainance-influxdb
GRAFANA_C := grafainance-grafana
SCRAPER_C := grafainance-scraper-cron
# Prefer the local venv created by `make venv`, fall back to system python3.
PYTHON   ?= $(shell [ -x .venv/bin/python ] && echo .venv/bin/python || echo python3)
PY_VERSION := 3.11
DASH     ?= market-overview

.PHONY: help up down restart ps logs logs-scraper logs-grafana logs-proxy \
        scrape test check-dashboards export lock venv backup clean

help: ## Show this help
	@grep -hE '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) \
	  | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-18s\033[0m %s\n", $$1, $$2}'

# --- Stack -----------------------------------------------------------------

up: ## Build and start all services
	$(COMPOSE) up -d --build

down: ## Stop services (volumes preserved)
	$(COMPOSE) down

restart: ## Restart all services
	$(COMPOSE) restart

ps: ## Show service status
	$(COMPOSE) ps

logs: ## Tail logs for all services
	$(COMPOSE) logs -f --tail=100

logs-scraper: ## Tail scraper logs
	$(COMPOSE) logs -f --tail=100 scraper-cron

logs-grafana: ## Tail Grafana logs
	$(COMPOSE) logs -f --tail=100 grafana

logs-proxy: ## Tail api-proxy logs
	$(COMPOSE) logs -f --tail=100 api-proxy

scrape: ## Run all scrapers once now (SCRAPER=fear_greed|fred_series|aeco|lng_price for one)
ifdef SCRAPER
	docker exec $(SCRAPER_C) python $(SCRAPER)_scraper.py
else
	docker exec $(SCRAPER_C) python fear_greed_scraper.py
	docker exec $(SCRAPER_C) python fred_series_scraper.py
	docker exec $(SCRAPER_C) python aeco_scraper.py
	docker exec $(SCRAPER_C) python lng_price_scraper.py
endif

# --- Development -----------------------------------------------------------

test: ## Run the test suite
	$(PYTHON) -m pytest

check-dashboards: ## Validate dashboard JSON is parseable and provisioning-ready
	$(PYTHON) -m pytest tests/test_repo_layout.py -q

export: ## Export a live dashboard back to provisioning JSON (make export DASH=<uid>)
	$(PYTHON) export_dashboard.py $(DASH)

lock: ## Regenerate pinned requirements from the .in files
	uv pip compile scraper/requirements.in --python-version $(PY_VERSION) \
	  --custom-compile-command "make lock" --output-file scraper/requirements.txt
	uv pip compile requirements-dev.in --python-version $(PY_VERSION) \
	  --custom-compile-command "make lock" --output-file requirements-dev.txt

venv: ## Create .venv and install dev dependencies
	uv venv --python $(PY_VERSION) .venv
	uv pip install --python .venv -r requirements-dev.txt
	@echo "Activate with: source .venv/bin/activate"

# --- Operations ------------------------------------------------------------

backup: ## Back up InfluxDB and Grafana volumes into ./backups
	@mkdir -p backups
	@set -euo pipefail; \
	  set -a; source ./.env; set +a; \
	  ts=$$(date +%Y%m%d-%H%M%S); \
	  echo "Backing up InfluxDB..."; \
	  docker exec $(INFLUX_C) influx backup /tmp/backup-$$ts -t "$$INFLUXDB_TOKEN" >/dev/null; \
	  docker cp $(INFLUX_C):/tmp/backup-$$ts backups/influxdb-$$ts; \
	  docker exec $(INFLUX_C) rm -rf /tmp/backup-$$ts; \
	  echo "Backing up Grafana..."; \
	  docker run --rm --volumes-from $(GRAFANA_C) -v "$(PWD)/backups:/backup" alpine \
	    tar czf /backup/grafana-$$ts.tar.gz -C /var/lib/grafana .; \
	  echo "Wrote backups/influxdb-$$ts and backups/grafana-$$ts.tar.gz"

clean: ## Remove local Python caches
	find . -name __pycache__ -type d -prune -exec rm -rf {} +
	rm -rf .pytest_cache
