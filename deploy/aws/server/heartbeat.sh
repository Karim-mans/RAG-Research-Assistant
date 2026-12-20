#!/bin/bash
# Once a minute (rag-heartbeat.timer): when the site answers its health check through the proxy, count one healthy
# minute in CloudWatch. The SiteDown alarm (template.yaml) emails Karim when no healthy minute arrives, so a stopped
# container, a stopped proxy and a dead server all raise it, and nothing is sent when the site is down.
set -euo pipefail

# The site's domain, written by start.sh; empty while the site is private (reached only through the tunnel).
domain=$(tr -d '[:space:]' < "${RAG_SITE_DOMAIN_FILE:-/opt/rag/site-domain}" 2>/dev/null || true)
if [ -n "$domain" ]; then
  # Through the proxy on this machine, under the domain's name: the certificate must be valid for it, so an expired
  # or missing certificate counts as down. Plain HTTP would only get the redirect to HTTPS.
  target=(--resolve "$domain:443:127.0.0.1" "https://$domain/api/health")
else
  target=(http://127.0.0.1/api/health)
fi

# Only a 200 counts: a redirect is not the API answering. While the daily run has stopped the site on purpose, the
# minute counts as healthy, so the alarm does not email every night; a run that fails emails its own alert.
if ! bash "$(dirname "$0")/daily-running.sh"; then
  # A run killed outright cannot end its own pause (daily.sh), and the web server would go on promising a return.
  rm -f "${RAG_PAUSED_FILE:-/data/public/paused}"
  status=$(curl --silent --max-time 10 --output /dev/null --write-out '%{http_code}' "${target[@]}" || true)
  [ "$status" = 200 ] || exit 0
fi
aws cloudwatch put-metric-data --namespace RAGAssistant --metric-name Healthy --value 1 --unit Count
