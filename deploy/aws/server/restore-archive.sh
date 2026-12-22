#!/bin/bash
# Puts a night's copy of the full archive back on the data disk:
#   sudo bash /opt/rag/server/restore-archive.sh DAY      (DAY as in the bucket's backups/DAY/, e.g. 2026-12-15)
# The archive it replaces is moved aside to archive/replaced-TIME/, not deleted. The search index stays: it was built from
# the replaced archive, so a note beside it tells the next nightly run to expect documents collected again under other
# numbers (scripts/daily/checks.py). Without the note every later run would refuse its own index.
set -euo pipefail

day=${1:?usage: restore-archive.sh DAY (a folder under backups/ in the bucket)}
set -a; [ -n "${RAG_BUCKET:-}" ] || . /opt/rag/site.env; set +a
data=${RAG_DATA:-/data}
archive=$data/archive/eia.sqlite3

# The nightly run's own lock, held to the end: neither can start beside the other.
exec 9>"${RAG_DAILY_LOCK:-/run/rag-daily.lock}"
flock -n 9 || { echo "The daily run is going; nothing changed. Try again when it has ended." >&2; exit 1; }
if [ -e "$archive.checkout.json" ]; then
  echo "The Mac has the archive checked out, and would write over a restored one; nothing changed." >&2
  exit 1
fi

part=$data/archive/.eia.restore
trap 'rm -f "$part"' EXIT
aws s3 cp --only-show-errors "s3://$RAG_BUCKET/backups/$day/eia.sqlite3" "$part"
python3 - "$part" <<'PY' || { echo "backups/$day/ holds no sound archive; nothing changed." >&2; exit 1; }
import sqlite3, sys
db = sqlite3.connect(f"file:{sys.argv[1]}?mode=ro&immutable=1", uri=True)
sound = db.execute("PRAGMA quick_check").fetchone()[0] == "ok" and db.execute("SELECT count(*) FROM snapshots").fetchone()[0]
sys.exit(not sound)
PY
chown 1000:1000 "$part"

docker compose --project-name rag-assistant stop api
aside="$data/archive/replaced-$(date -u +%Y%m%dT%H%M%SZ)"
mkdir -p "$aside"
# With the files SQLite may keep beside it, which belong to the replaced archive alone.
find "$data/archive" -maxdepth 1 -type f -name 'eia.sqlite3*' ! -name '*.lock' -exec mv {} "$aside/" \;
mv "$part" "$archive"
echo "$day" > "$data/index/archive-restored"
systemctl restart rag-assistant
echo "Restored the archive of backups/$day/; the one it replaced is in $aside. The next nightly run rebuilds the index from it."
