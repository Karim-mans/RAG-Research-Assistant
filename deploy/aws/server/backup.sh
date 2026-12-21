#!/bin/bash
# Once a day (rag-backup.timer): copy visitors' saved runs and feedback, and the question log, off the server, to
# s3://BUCKET/backups/DAY/runs.tar.gz, the published briefings to backups/DAY/briefings.tar.gz and, apart from them, the
# private briefing store (drafts, night lists, research runs, spend and marks) to backups/DAY/briefing-trials.tar.gz. The bucket
# deletes backups after 7 days (template.yaml), so nothing outlives the 90-day retention rule by more than a week. It
# runs as the API's user (rag-backup.service), so any file SQLite creates beside the live databases stays writable by
# the API.
# Each success counts one backup in CloudWatch; the BackupMissing alarm emails when none has arrived for 26 hours.
set -euo pipefail

: "${RAG_BUCKET:?}"
runs=${RAG_DATA:-/data}/runs
# Beside the bundles and in none of them (scripts/briefing/published.py), so nothing else can make them again.
briefings=${RAG_DATA:-/data}/index/briefings
# The private store beside the archive (Paths.briefings in scripts/daily/run.py; /srv/rag/archive in the container).
trials=${RAG_DATA:-/data}/archive/briefings
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

# Nothing to back up until the API has made its run store; failing here leaves the alarm to say so.
[ -s "$runs/runs.sqlite3" ] || { echo "No run store in $runs yet." >&2; exit 1; }

# SQLite's own backup copies a consistent state while the API keeps writing; a plain file copy might not.
mkdir "$work/runs"
for database in "$runs"/*.sqlite3; do
  python3 - "$database" "$work/runs/$(basename "$database")" <<'PY'
import sqlite3, sys
source, copy = sqlite3.connect(sys.argv[1]), sqlite3.connect(sys.argv[2])
source.backup(copy)
copy.close(), source.close()
PY
done
tar -czf "$work/runs.tar.gz" -C "$work/runs" .

day=$(date -u +%F)
aws s3 cp --only-show-errors "$work/runs.tar.gz" "s3://$RAG_BUCKET/backups/$day/runs.tar.gz"
# None before the first is published. Each is written in one step, so a copy taken meanwhile holds whole files.
if [ -d "$briefings" ]; then
  tar -czf "$work/briefings.tar.gz" -C "$briefings" .
  aws s3 cp --only-show-errors "$work/briefings.tar.gz" "s3://$RAG_BUCKET/backups/$day/briefings.tar.gz"
fi
if [ -d "$trials" ]; then
  tar -czf "$work/briefing-trials.tar.gz" -C "$trials" .
  aws s3 cp --only-show-errors "$work/briefing-trials.tar.gz" "s3://$RAG_BUCKET/backups/$day/briefing-trials.tar.gz"
fi
aws cloudwatch put-metric-data --namespace RAGAssistant --metric-name BackedUp --value 1 --unit Count
echo "Backed up $(ls "$work/runs" | tr '\n' ' ')to backups/$day/."
