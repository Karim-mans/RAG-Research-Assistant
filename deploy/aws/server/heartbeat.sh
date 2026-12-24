#!/bin/bash
# Once a minute (rag-heartbeat.timer): when the site works, seen through the proxy, count one healthy minute in
# CloudWatch: the home page and a data file answer, and, except during the nightly run, so does the API, with room on
# the disk for a question. The SiteDown alarm (template.yaml) emails Karim when no healthy minute arrives, so a stopped
# container, a stopped proxy, pages that are missing and a dead server all raise it; nothing is sent when the site is down.
set -euo pipefail

public=${RAG_PUBLIC:-/data/public}
# The site's domain, written by start.sh; empty while the site is private (reached only through the tunnel).
domain=$(tr -d '[:space:]' < "${RAG_SITE_DOMAIN_FILE:-/opt/rag/site-domain}" 2>/dev/null || true)

answers() {  # answers PATH: whether the site gives it with a 200. A redirect is not an answer.
  local target=("http://127.0.0.1$1")
  # Through the proxy on this machine, under the domain's name: the certificate must be valid for it, so an expired
  # or missing certificate counts as down. Plain HTTP would only get the redirect to HTTPS.
  [ -z "$domain" ] || target=(--resolve "$domain:443:127.0.0.1" "https://$domain$1")
  [ "$(curl --silent --max-time 10 --output /dev/null --write-out '%{http_code}' "${target[@]}" || true)" = 200 ]
}

data_file() {  # The forecast index the pages read first, or the pointer when the served bundle has no forecast files,
  # which is published as an empty folder.
  local version
  version=$(sed -n 's/.*"version": *"\([^"]*\)".*/\1/p' "$public/forecasts/current.json" 2>/dev/null || true)
  if [ -d "$public/forecasts/$version" ] && [ -z "$(ls "$public/forecasts/$version")" ]; then
    echo current.json
  else
    echo "$version/index.json"
  fi
}

disk_full() {  # Every question is saved, so with no room left each one fails, though the API's health check answers.
  local free
  free=$(df -Pk "$public" 2>/dev/null | awk 'NR == 2 { print int($4 / 1024) }' || true)
  [ -n "$free" ] && [ "$free" -lt 100 ]  # room that cannot be read is not a full disk
}

# The web server serves the pages and their data files whatever the API does: ask for one of each.
pages=up
answers / && answers "/api/forecasts/$(data_file)" || pages=down
# While the daily run is going it has stopped the API on purpose, so its health check would email every night.
if ! bash "$(dirname "$0")/daily-running.sh"; then
  # A run killed outright cannot end its own pause (daily.sh), and the web server would go on promising a return.
  rm -f "$public/paused"
  answers /api/health && ! disk_full || exit 0
fi
[ "$pages" = up ] || exit 0
aws cloudwatch put-metric-data --namespace RAGAssistant --metric-name Healthy --value 1 --unit Count
