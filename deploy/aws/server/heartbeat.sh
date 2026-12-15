#!/bin/bash
# Once a minute (rag-heartbeat.timer): when the site answers its health check through the proxy, count one healthy
# minute in CloudWatch. The SiteDown alarm (template.yaml) emails Karim when no healthy minute arrives, so a stopped
# container, a stopped proxy and a dead server all raise it, and nothing is sent when the site is down.
set -euo pipefail

# Only a 200 counts: once the site has a domain, the proxy answers plain HTTP with a redirect even when the API is down.
status=$(curl --silent --max-time 10 --output /dev/null --write-out '%{http_code}' http://127.0.0.1/api/health || true)
[ "$status" = 200 ] || exit 0
aws cloudwatch put-metric-data --namespace RAGAssistant --metric-name Healthy --value 1 --unit Count
