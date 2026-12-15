#!/bin/bash
# Once a day (rag-backup.timer): copy visitors' saved runs and feedback, and the question log, off the server, to
# s3://BUCKET/backups/DAY/runs.tar.gz. The bucket deletes backups after 90 days (template.yaml), the retention rule.
# Each success counts one backup in CloudWatch; the BackupMissing alarm emails when none has arrived for 26 hours.
set -euo pipefail

: "${RAG_BUCKET:?}"
runs=${RAG_DATA:-/data}/runs
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

# SQLite's own backup copies a consistent state while the API keeps writing; a plain file copy might not.
mkdir "$work/runs"
for database in "$runs"/*.sqlite3; do
  python3 -c 'import sqlite3, sys; sqlite3.connect(sys.argv[1]).backup(sqlite3.connect(sys.argv[2]))' \
    "$database" "$work/runs/$(basename "$database")"
done
tar -czf "$work/runs.tar.gz" -C "$work/runs" .

day=$(date -u +%F)
aws s3 cp --only-show-errors "$work/runs.tar.gz" "s3://$RAG_BUCKET/backups/$day/runs.tar.gz"
aws cloudwatch put-metric-data --namespace RAGAssistant --metric-name BackedUp --value 1 --unit Count
echo "Backed up $(ls "$work/runs" | tr '\n' ' ')to backups/$day/."
