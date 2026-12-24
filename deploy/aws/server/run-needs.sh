#!/bin/bash
# How many MB the nightly run needs free on the data disk: run-needs.sh DATA (daily.sh asks before it starts).
# A run takes the most when it stages the new index beside the served one, together with a copy of the vector store's
# database that it deletes again (_copy_store in scripts/deploy/bundle.py). Both grow with the index, so this reads
# their sizes: the served bundle's, which the new one is close to, and the database's. What is not there yet counts as
# nothing, so a first run is never held back.
set -euo pipefail
data=${1:?}
growth=500  # MB for what an ordinary night adds
size() {
  local total
  total=$(du -cm "$@" 2>/dev/null | tail -n 1 | cut -f 1) || true
  echo "${total:-0}"
}
# What a run that was killed left staged is deleted by the next one before anything else (clear_stale_staging).
echo $(($(size "$data/index/current/") + $(size "$data/chroma/chroma.sqlite3") + growth - $(size "$data"/index/.staging-*)))
