#!/bin/bash
# The news-attention trial (python -m scripts.news_attention): news-trial.sh night, from news-trial.timer, or report
# or plan by hand (deploy/aws/site.sh news-trial). It asks GDELT's free search for a few daily counts, in a container
# of its own beside the running site: no keys, no archive, at most 128 MB of memory. It stops nothing and shows
# visitors nothing. Its record is /data/news-trial/trial.jsonl.
set -euo pipefail

: "${RAG_PARAMETERS:?} ${RAG_API_REPOSITORY:?}"
image_tag=$(aws ssm get-parameter --name "$RAG_PARAMETERS/image-tag" --query Parameter.Value --output text)
install -d -o 1000 -g 1000 /data/news-trial  # the app's user in the image
# --init passes on the stop that news-trial-off or the service's time limit sends.
docker run --rm --init --memory 128m --memory-swap 128m --volume /data/news-trial:/trial \
  "$RAG_API_REPOSITORY:$image_tag" \
  python -m scripts.news_attention "${1:?night, report or plan}" --log /trial/trial.jsonl
