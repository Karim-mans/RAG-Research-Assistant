#!/bin/bash
# Puts a backup's saved runs, feedback and question log back on the data disk, and its published briefings if it has
# them:
#   sudo bash /opt/rag/server/restore.sh DAY      (DAY as in the bucket's backups/DAY/, e.g. 2026-12-15)
# The files it replaces are moved aside to runs/replaced-TIME/ and index/briefings-replaced-TIME/, not deleted. The API
# is stopped while they change and the site is restarted afterwards; its start publishes the briefings again.
set -euo pipefail

day=${1:?usage: restore.sh DAY (a folder under backups/ in the bucket)}
set -a; [ -n "${RAG_BUCKET:-}" ] || . /opt/rag/site.env; set +a
runs=${RAG_DATA:-/data}/runs
briefings=${RAG_DATA:-/data}/index/briefings
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

aws s3 cp --only-show-errors "s3://$RAG_BUCKET/backups/$day/runs.tar.gz" "$work/runs.tar.gz"
mkdir "$work/runs"
tar -xzf "$work/runs.tar.gz" -C "$work/runs"
[ -s "$work/runs/runs.sqlite3" ] || { echo "backups/$day/ holds no run store; nothing changed." >&2; exit 1; }
# A backup from before the first briefing was published has none.
mkdir "$work/briefings"
if aws s3 cp --only-show-errors "s3://$RAG_BUCKET/backups/$day/briefings.tar.gz" "$work/briefings.tar.gz" 2>/dev/null; then
  tar -xzf "$work/briefings.tar.gz" -C "$work/briefings"
fi

docker compose --project-name rag-assistant stop api
aside="$runs/replaced-$(date -u +%Y%m%dT%H%M%SZ)"
mkdir -p "$aside"
find "$runs" -maxdepth 1 -type f -name '*.sqlite3*' -exec mv {} "$aside/" \;
cp "$work/runs/"*.sqlite3 "$runs/"
chown -R 1000:1000 "$runs"
if [ -n "$(ls -A "$work/briefings")" ]; then
  [ -d "$briefings" ] && mv "$briefings" "$briefings-replaced-$(date -u +%Y%m%dT%H%M%SZ)"
  cp -R "$work/briefings" "$briefings"
  chown -R 1000:1000 "$briefings"
fi
systemctl restart rag-assistant
echo "Restored backups/$day/; the files it replaced are in $aside."
