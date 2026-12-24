#!/bin/bash
# Every morning (rag-daily-watch.timer, after the longest a night can take): emails when no nightly run has ended since
# 03:30 UTC. A run that ends badly emails for itself (daily.sh); this notices the ones that cannot: never started,
# killed outright with the script, or unable to send. daily.sh writes the mark this reads as it ends.
# Quiet while the nightly run is switched off on purpose (deploy/aws/site.sh daily-off): its timer is then installed but
# off. A mark on the data disk with no timer installed is a server that was replaced, which does not keep the switch.
set -euo pipefail

: "${RAG_PARAMETERS:?}"
ended=${RAG_DAILY_DATA:-/data}/daily-run-ended
night=${RAG_DAILY_NIGHT:-03:30}

on=yes
systemctl is-enabled --quiet daily-run.timer || on=no
if [ "$on" = no ] && systemctl cat daily-run.timer >/dev/null 2>&1; then
  rm -f "$ended"  # the count starts again once it is switched on
  exit 0
fi
if [ ! -e "$ended" ]; then
  # Nothing to compare with yet, so the first morning only starts the count.
  [ "$on" = no ] || date -u +%FT%TZ > "$ended"
  exit 0
fi
! bash "$(dirname "$0")/daily-running.sh" || exit 0  # one is going now, and will say how it went
last=$(cat "$ended")
[[ "$last" < "$(date -u +%F)T$night:00Z" ]] || exit 0  # both written 2026-12-15T03:30:00Z, so in order as text

why="Its log: journalctl -u daily-run on the server. Run it now with deploy/aws/site.sh daily-run, or wait for the next night. If you skipped the night on purpose, there is nothing to do."
[ "$on" = yes ] || why="The nightly run is not switched on, which happens when the server is replaced: switch it on with deploy/aws/site.sh daily-on, or stop these emails with deploy/aws/site.sh daily-off."
topic=$(aws ssm get-parameter --name "$RAG_PARAMETERS/alert-topic" --query Parameter.Value --output text)
aws sns publish --topic-arn "$topic" --subject "Daily ingestion did not run last night" \
  --message "No nightly run has ended since $last, so the site still serves what it had then. $why" >/dev/null
