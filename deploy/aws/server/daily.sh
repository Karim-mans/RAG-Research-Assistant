#!/bin/bash
# The daily ingestion run on the server (python -m scripts.daily), from daily-run.timer at 03:30 UTC or by hand
# (deploy/aws/site.sh daily-run). The server has 2 GB of memory and the API alone uses most of it, so the API is
# stopped for the run, with extra swap on the data disk, and started again afterwards on whichever index is then
# current: the new one if the run switched it, else the one it was serving. Meanwhile the web server keeps the pages
# built from ready-made files up, and says that the rest is paused and about when it is back (deploy/Caddyfile).
# A run that does not succeed emails its reason through the site's alert topic. The run's container cannot reach
# AWS, so it writes the alert to a file and this script sends it; a run killed before it could write one (out of
# memory, say) is emailed from its exit status. Keys go into the container's environment only, never printed.
set -euo pipefail

: "${RAG_BUCKET:?} ${RAG_PARAMETERS:?} ${RAG_API_REPOSITORY:?} ${RAG_PROXY_REPOSITORY:?}"
here=$(cd "$(dirname "$0")" && pwd)
data=${RAG_DAILY_DATA:-/data}  # the data disk; elsewhere only in tests (tests/test_aws_daily.py)
# Ingestion's own daily spend cap in dollars (Karim, 2026-12-14); the first backfill is run by hand with more.
cap=${INGESTION_DAILY_CAP_USD:-0.20}
# "on" for a backfill by hand that should add more passages than the run's growth limits (scripts/daily/growth.py).
allow_growth=${RAG_DAILY_ALLOW_GROWTH:-off}

parameter() {  # As in start.sh: one parameter under the prefix, SecureStrings decrypted.
  aws ssm get-parameter --name "$RAG_PARAMETERS/$1" --with-decryption --query Parameter.Value --output text
}

topic=$(aws ssm get-parameter --name "$RAG_PARAMETERS/alert-topic" --query Parameter.Value --output text)
email() {  # email SUBJECT FILE: SNS subjects are at most 100 characters.
  aws sns publish --topic-arn "$topic" --subject "${1:0:99}" --message "file://$2" >/dev/null \
    || echo "Could not email the alert: $1" >&2
}

# One run at a time: a nightly run could otherwise start while a backfill started by hand is still going.
exec 9>"${RAG_DAILY_LOCK:-/run/rag-daily.lock}"
flock -n 9 || { echo "Another daily run is still going." >&2; exit 2; }
# Nor while a deploy or restart is starting the site: both would need the memory. Emailed, since a nightly run
# skipped this way would otherwise pass unnoticed.
if [ "$(systemctl is-active rag-assistant || true)" = activating ]; then
  body=$(mktemp)
  printf 'The site was starting (a deploy or restart) at %s UTC, so the daily run did not start. The next one runs at 03:30 UTC, or start one with deploy/aws/site.sh daily-run.\n' \
    "$(date -u +%H:%M)" > "$body"
  email "Daily ingestion skipped: the site was starting" "$body"
  rm -f "$body"
  exit 2
fi
# From here the run counts as going (daily-running.sh): the heartbeat checks the pages, not the API, and restarts
# wait for it, until restore() has the site back.
pid_file=${RAG_DAILY_PID_FILE:-/run/rag-daily.pid}
echo $$ > "$pid_file"

if [ ! -d "$data/chroma" ]; then
  echo "No vector store at $data/chroma: upload it first with deploy/aws/site.sh chroma." >&2
  exit 2
fi

OPENAI_API_KEY=$(parameter openai-api-key)
COHERE_API_KEY=$(parameter cohere-api-key)
image_tag=$(parameter image-tag)
# EIA's data API key, optional here: without it the run goes ahead and reports that source as failed. get-parameters
# answers a missing name with no value instead of an error, read here as empty.
EIA_API_KEY=$(aws ssm get-parameters --names "$RAG_PARAMETERS/eia-api-key" --with-decryption \
  --query "Parameters[0].Value || ''" --output text)
# Whether the run prepares the Latest changes cards' explanations (paid): "on" or "off", set with
# deploy/aws/site.sh explanations-on or explanations-off. Never set reads as off.
explanations=$(aws ssm get-parameters --names "$RAG_PARAMETERS/daily-explanations" \
  --query "Parameters[0].Value || 'off'" --output text)
# Whether the run reads GDELT's daily files for the weekly news history (free, at most 10 files a night): "on" or
# "off", set with deploy/aws/site.sh news-on or news-off. Never set reads as off.
news_attention=$(aws ssm get-parameters --names "$RAG_PARAMETERS/daily-news-attention" \
  --query "Parameters[0].Value || 'off'" --output text)
export OPENAI_API_KEY COHERE_API_KEY EIA_API_KEY RAG_DATA=$data RAG_PUBLIC=$data/public
export RAG_API_IMAGE="$RAG_API_REPOSITORY:$image_tag" RAG_PROXY_IMAGE="$RAG_PROXY_REPOSITORY:$image_tag"
export COMPOSE_FILE="$here/compose.yaml:$here/compose.server.yaml"
# The compose file requires the visitor key to start the API; the run's container never uses it.
export RAG_API_VISITOR_KEY=not-used-by-the-daily-run

# 2 GB more swap on the data disk, on only during the run (the system disk already holds a 2 GB swap file).
swap=$data/swapfile
if [ ! -f "$swap" ]; then
  fallocate -l 2G "$swap" && chmod 600 "$swap" && mkswap "$swap" >/dev/null
fi
swapon --show=NAME --noheadings | grep -qx "$swap" || swapon "$swap"

alert=$data/archive/.daily-alert.txt  # /srv/rag/archive/.daily-alert.txt in the container
rm -f "$alert"
# About when the site is back, for the web server to tell visitors: nights have taken 82 to 92 minutes, so 95 from
# now, rounded up to five. Counted by hand, since date has no one way to add minutes.
paused=$data/public/paused
IFS=: read -r hour minute <<< "$(date -u +%H:%M)"
back=$(( (10#$hour * 60 + 10#$minute + 95 + 4) / 5 * 5 % 1440 ))
back=$(printf '%02d:%02d UTC' $((back / 60)) $((back % 60)))
# The bundle named now, noted before anything stops: the run's end and the next start then record a switch it makes,
# even if the run is killed. Without the note the run does not start, so no switch can be undone by a later start.
if ! bash "$here/record-bundle.sh" "$data" --run-starts; then
  body=$(mktemp)
  printf 'The bundle the site serves could not be looked up at %s UTC, so the daily run did not start (a switch it made could be undone by the next start). The next one runs at 03:30 UTC, or start one with deploy/aws/site.sh daily-run.\n' \
    "$(date -u +%H:%M)" > "$body"
  email "Daily ingestion skipped: the served bundle could not be noted" "$body"
  rm -f "$body" "$pid_file"
  swapoff "$swap" || true
  exit 2
fi

restore() {  # Whatever happened, the site comes back, started as at every boot (start.sh, with its real keys).
  local code=$?
  set +e  # a failed step here must not stop the restart at the end
  swapoff "$swap"
  # start.sh serves the bundle the parameter names, so a bundle the run switched to is recorded there first.
  bash "$here/record-bundle.sh" "$data" --run-ends || echo "Could not record the bundle served; the next start tries again." >&2
  # Still counted as going while the index loads (minutes), else the nightly restart would raise the down alarm.
  echo "$$ restarting" > "$pid_file"
  systemctl restart rag-assistant
  local restarted=$?
  rm -f "$pid_file" "$paused"
  if [ "$restarted" -ne 0 ]; then  # reported even after a run that succeeded, and the run then counts as failed
    local body
    body=$(mktemp)
    printf 'The API did not start again after the daily run (systemctl restart rag-assistant exited %s), so the parts of the site that need it are down. Look with deploy/aws/site.sh status; docs/aws.md, "When the site is down".\n' \
      "$restarted" > "$body"
    email "Daily ingestion: the API did not come back after the run" "$body"
    rm -f "$body"
    [ "$code" -ne 0 ] || code=1
  fi
  exit "$code"
}
trap restore EXIT

mkdir -p "$data/public"
echo "$back" > "$paused"
docker compose stop api
status=0
docker compose run --rm --no-deps -e INGESTION_DAILY_CAP_USD="$cap" -e RAG_DAILY_EXPLANATIONS="$explanations" \
  -e RAG_DAILY_ALLOW_GROWTH="$allow_growth" -e RAG_DAILY_NEWS_ATTENTION="$news_attention" \
  -e RAG_DAILY_ALERT_FILE=/srv/rag/archive/.daily-alert.txt api \
  python -m scripts.daily --bundle-root /srv/rag/index --db /srv/rag/archive/eia.sqlite3 \
  --chroma-dir /srv/rag/chroma || status=$?

if [ -s "$alert" ]; then
  body=$(mktemp)
  tail -n +2 "$alert" > "$body"
  email "$(head -n 1 "$alert")" "$body"
  rm -f "$body"
elif [ "$status" -ne 0 ]; then
  body=$(mktemp)
  printf 'The daily run stopped with exit status %s before it could report why (137 means it ran out of memory).\nIts log: journalctl -u daily-run on the server.\n' \
    "$status" > "$body"
  email "Daily ingestion stopped without a report" "$body"
  rm -f "$body"
fi

# Off the server: the archive copy this run took before collecting (its backup step), to the bucket's backups/DAY/,
# which the bucket keeps for 7 days (Karim, 2026-12-15). The server's archive is the only full one from the first
# run on. A run that stopped before its backup step leaves no new copy (before the first run, not even the folder),
# and nothing is uploaded. After the run's own email, so nothing here can keep that one from going out.
night_copy=$(find "$data/archive/backups" -maxdepth 1 -name '*-before-daily.sqlite3' -newer "$pid_file" 2>/dev/null \
  | sort | tail -n 1 || true)
if [ -n "$night_copy" ] && ! aws s3 cp --only-show-errors "$night_copy" "s3://$RAG_BUCKET/backups/$(date -u +%F)/eia.sqlite3"; then
  body=$(mktemp)
  printf 'Tonight'"'"'s archive copy %s could not be uploaded to the bucket, so the newest off-server copy is older.\n' \
    "$(basename "$night_copy")" > "$body"
  email "Daily ingestion: the archive backup was not uploaded" "$body"
  rm -f "$body"
fi
exit "$status"
