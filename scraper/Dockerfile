FROM python:3.11-slim

LABEL maintainer="Grafainance"
LABEL description="Market data scrapers for Grafainance, scheduled by supercronic"

WORKDIR /app

# ---------------------------------------------------------------------------
# supercronic — cron designed for containers: it logs job output to stdout,
# runs fine unprivileged, and does not assume PID 1 or a syslog socket the way
# Debian's crond does.
#
# The checksums below are SHA256 values computed from binaries whose upstream
# SHA1 sums (published on the release page) were verified first. To bump the
# version, download both binaries, check them against the release page's
# SHA1SUMs, then record their sha256sum here.
# ---------------------------------------------------------------------------
ARG TARGETARCH=amd64
ARG SUPERCRONIC_VERSION=v0.2.49

RUN set -eux; \
    case "${TARGETARCH}" in \
        amd64) SUPERCRONIC_SHA256=a53ae236602c7338aba3fbaff40bda6300eae3b9fedb8261eb06cfe3724430c1 ;; \
        arm64) SUPERCRONIC_SHA256=02aa0cb229ba09050cba6638059dadb9eedc2276632ea43d6a57a2f8c1629dd5 ;; \
        *) echo "unsupported TARGETARCH: ${TARGETARCH}" >&2; exit 1 ;; \
    esac; \
    apt-get update; \
    apt-get install -y --no-install-recommends curl; \
    curl -fsSLo /usr/local/bin/supercronic \
        "https://github.com/aptible/supercronic/releases/download/${SUPERCRONIC_VERSION}/supercronic-linux-${TARGETARCH}"; \
    echo "${SUPERCRONIC_SHA256}  /usr/local/bin/supercronic" | sha256sum -c -; \
    chmod +x /usr/local/bin/supercronic; \
    apt-get purge -y --auto-remove curl; \
    rm -rf /var/lib/apt/lists/*

# Install dependencies
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy scraper scripts
COPY common.py .
COPY healthcheck.py .
COPY fear_greed_scraper.py .
COPY aeco_scraper.py .
COPY lng_price_scraper.py .
COPY fred_series_scraper.py .

# Schedule and entrypoint
COPY crontab .
COPY entrypoint.sh .

# Run as non-root user. /app/state holds the run markers the healthcheck reads.
RUN useradd -m -r scraper \
    && chmod +x /app/entrypoint.sh \
    && mkdir -p /app/state \
    && chown -R scraper:scraper /app
USER scraper

# Validate the crontab at build time so a syntax error fails the build rather
# than the deploy.
RUN supercronic -test /app/crontab

ENTRYPOINT ["/app/entrypoint.sh"]
