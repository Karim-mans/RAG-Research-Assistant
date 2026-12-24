#!/bin/bash
# Every ten minutes (rag-disk-watch.timer): emails when a disk of the server is getting full. A full data disk fails
# every question, though the pages stay up, and keeps the nightly run from starting; a full system disk fails the next
# deploy.
# One email a day for a disk that stays low, whatever is going on in between: a run that fails for want of room emails
# itself (daily.sh), and a data disk with no room left raises the SiteDown alarm (heartbeat.sh). The marks of the emails
# sent are in /run, not on the disks watched, so a restarted server emails again.
set -euo pipefail

: "${RAG_PARAMETERS:?}"
here=$(dirname "$0")
data=${RAG_SITE_DATA:-/data}
marks=${RAG_DISK_MARKS:-/run/rag-disk-watch}

warn_below() {  # warn_below MOUNT MEGABYTES WHY: emails when MOUNT has less than that left, unless it did in the last day.
  # Fails when the room cannot be read or the email cannot be sent. Each step says so itself, because the calls below
  # go on to the next disk then, and bash does not stop at a failed command in a function called that way.
  local free topic mark
  free=$(df -Pk "$1" | awk 'NR == 2 { print int($4 / 1024) }') && [ -n "$free" ] \
    || { echo "The room left on $1 could not be read." >&2; return 1; }
  [ "$free" -lt "$2" ] || return 0
  mark=$marks/${1//\//_}
  [ -z "$(find "$mark" -mmin -1440 2>/dev/null)" ] || return 0
  topic=$(aws ssm get-parameter --name "$RAG_PARAMETERS/alert-topic" --query Parameter.Value --output text) || return 1
  aws sns publish --topic-arn "$topic" --subject "The server's disk $1 is getting full: $free MB left" \
    --message "$3 What to do: docs/aws.md, \"When a disk is getting full\". This email comes once a day while less than $2 MB are left on $1." >/dev/null || return 1
  mkdir -p "$marks" && touch "$mark"  # after the email, so that one that could not be sent is tried again in ten minutes
}

# The nightly run, a new bundle and a deploy use several GB for a while, so while one is going only a disk that is
# nearly full counts. Between them the data disk needs the room of the next run, which grows with the index: the email
# comes 2,000 MB before the run would no longer start (daily.sh), which even a night with one of Ofgem's quarterly
# price caps (about 12,000 passages) does not use up.
needs=$(bash "$here/run-needs.sh" "$data")
data_limit=$((needs + 2000)) system_limit=2000
if bash "$here/daily-running.sh" || [ "$(systemctl is-active rag-assistant || true)" = activating ]; then
  data_limit=1000 system_limit=500
fi
failed=0
warn_below "$data" "$data_limit" \
  "The data disk holds the archive, the index, and visitors' questions and answers. The nightly run needs about $needs MB free, most of it to build the new index beside the served one, and does not start with less. If the disk fills up, every question fails, while the pages stay up." || failed=1
warn_below / "$system_limit" \
  "The system disk holds Docker and the site's images. A deploy needs about 1.2 GB more. If the disk fills up, deploys fail and the site may not start again." || failed=1
exit "$failed"
