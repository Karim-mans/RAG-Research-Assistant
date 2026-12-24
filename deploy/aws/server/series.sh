#!/bin/bash
# series.sh off|on|status [ID...]: take data series off every published file at once, or put them back
# (python -m scripts.deploy series). series.sh headlines off|on|status [ID...] does the same for the outlets of the
# headline strip, series.sh news-meter on|off|status for the Oil and Gas pages' news meter, and series.sh briefings
# on|off|status publishes the next nights' briefings or keeps them as private trials (and show, correct, withdraw or
# restore a published one). series.sh answer remove|add ID takes a shared answer down or puts it back (python -m
# api.shared). Run from the Mac with deploy/aws/site.sh series, headlines, news-on, news-off, briefings or answer.
# It starts a container of its own beside whatever is running, so it works during the nightly run too, and neither the
# API nor the web server restarts.
set -euo pipefail

: "${RAG_PARAMETERS:?} ${RAG_API_REPOSITORY:?} ${RAG_PROXY_REPOSITORY:?}"
here=$(cd "$(dirname "$0")" && pwd)
data=${RAG_DATA:-/data}
what=series
case "${1:-}" in headlines|news-meter|briefings|answer) what=$1; shift ;; esac

image_tag=$(aws ssm get-parameter --name "$RAG_PARAMETERS/image-tag" --query Parameter.Value --output text)
export RAG_DATA=$data RAG_PUBLIC=$data/public
export RAG_API_IMAGE="$RAG_API_REPOSITORY:$image_tag" RAG_PROXY_IMAGE="$RAG_PROXY_REPOSITORY:$image_tag"
export COMPOSE_FILE="$here/compose.yaml:$here/compose.server.yaml"
# The compose file requires the visitor key to start the API; this container never uses it.
export RAG_API_VISITOR_KEY=not-used-here

if [ "$what" = answer ]; then  # kept in the run store, which the API reads for each request
  docker compose run --rm --no-deps -T api python -m api.shared "$@"
  exit
fi
# Publishing briefings is refused before ten trial nights, which are counted in the private store beside the archive.
[ "$what" != briefings ] || set -- "$@" --private /srv/rag/archive/briefings
docker compose run --rm --no-deps -T api python -m scripts.deploy "$what" "$@" --root /srv/rag/index --public /srv/public
