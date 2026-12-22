#!/bin/bash
# Puts a backup's saved runs, feedback and question log back on the data disk, and its published briefings and private
# briefing store if it has them:
#   sudo bash /opt/rag/server/restore.sh DAY      (DAY as in the bucket's backups/DAY/, e.g. 2026-12-15)
# The files it replaces are moved aside to runs/replaced-TIME/, index/briefings-replaced-TIME/ and
# archive/briefings-replaced-TIME/, not deleted. The API is stopped while they change and the site is restarted
# afterwards; its start publishes the briefings again. The private store goes back only beside the archive, where
# nothing is served, and a briefing archive holding anything but plain files and folders inside it is refused before
# anything changes, so no restore can place a draft where it is served. A briefing archive that the backup has but that
# cannot be downloaded also stops the restore before anything changes.
set -euo pipefail

day=${1:?usage: restore.sh DAY (a folder under backups/ in the bucket)}
set -a; [ -n "${RAG_BUCKET:-}" ] || . /opt/rag/site.env; set +a
runs=${RAG_DATA:-/data}/runs
briefings=${RAG_DATA:-/data}/index/briefings
trials=${RAG_DATA:-/data}/archive/briefings  # Paths.briefings in scripts/daily/run.py
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

fetch() {  # fetch NAME WHAT: the backup's NAME.tar.gz into $work, if it has one; a failed download adds WHAT to $missing
  [[ $'\t'"$held"$'\t' == *$'\t'"backups/$day/$1.tar.gz"$'\t'* ]] || return 0
  aws s3 cp --only-show-errors "s3://$RAG_BUCKET/backups/$day/$1.tar.gz" "$work/$1.tar.gz" ||
    missing+="${missing:+ and }$2 ($1.tar.gz)"
}

unpack() {  # unpack NAME: a fetched NAME.tar.gz into $work/NAME; only plain files and folders
  mkdir "$work/$1"
  [ -e "$work/$1.tar.gz" ] || return 0
  python3 - "$work/$1.tar.gz" "$work/$1" <<'PY'
import os, sys, tarfile
archive, into = sys.argv[1:]
with tarfile.open(archive) as tar:
    members = tar.getmembers()
    for member in members:  # no link, device, absolute path or way up, so nothing lands outside the folder
        if not (member.isfile() or member.isdir()) or os.path.isabs(member.name) or ".." in member.name.split("/"):
            sys.exit(f"{os.path.basename(archive)} refused, nothing changed: {member.name!r} is not a plain file or "
                     "folder inside it.")
    tar.extractall(into, members, **({"filter": "data"} if hasattr(tarfile, "data_filter") else {}))
PY
}

put_back() {  # put_back FROM TO: replace the folder TO by FROM, keeping the old one aside
  [ -n "$(ls -A "$1")" ] || return 0
  [ -d "$2" ] && mv "$2" "$2-replaced-$(date -u +%Y%m%dT%H%M%SZ)"
  mkdir -p "$(dirname "$2")"
  cp -R "$1" "$2"
  chown -R 1000:1000 "$2"
}

aws s3 cp --only-show-errors "s3://$RAG_BUCKET/backups/$day/runs.tar.gz" "$work/runs.tar.gz"
mkdir "$work/runs"
tar -xzf "$work/runs.tar.gz" -C "$work/runs"
[ -s "$work/runs/runs.sqlite3" ] || { echo "backups/$day/ holds no run store; nothing changed." >&2; exit 1; }
# A backup from before the first briefing or trial has none, so the bucket is asked which it holds: a download that
# fails must not pass for "none".
held=$(aws s3api list-objects-v2 --bucket "$RAG_BUCKET" --prefix "backups/$day/" --query "Contents[].Key" --output text) || {
  echo "Could not see which briefings backups/$day/ holds; nothing changed. Run this again." >&2; exit 1; }
missing=
fetch briefings "the published briefings"
fetch briefing-trials "the private briefing store"
[ -z "$missing" ] || {
  echo "Not restored: backups/$day/ holds $missing, but the download failed; nothing changed. Run this again." >&2; exit 1; }
unpack briefings
unpack briefing-trials

docker compose --project-name rag-assistant stop api
aside="$runs/replaced-$(date -u +%Y%m%dT%H%M%SZ)"
mkdir -p "$aside"
find "$runs" -maxdepth 1 -type f -name '*.sqlite3*' -exec mv {} "$aside/" \;
cp "$work/runs/"*.sqlite3 "$runs/"
chown -R 1000:1000 "$runs"
put_back "$work/briefings" "$briefings"
put_back "$work/briefing-trials" "$trials"
systemctl restart rag-assistant
echo "Restored backups/$day/; the files it replaced are in $aside."
