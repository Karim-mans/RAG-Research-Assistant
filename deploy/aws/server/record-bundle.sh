#!/bin/bash
# record-bundle.sh DATA [--run-starts]: make the bundle a nightly run switched to the one every start serves.
# start.sh serves the bundle that Parameter Store names, and a run switches bundles on the disk. The run notes the name
# it found when it starts (--run-starts); its end (daily.sh) and every start (start.sh) then record the bundle served.
# So a run killed outright, or a reboot in the middle of it, does not undo its switch. A name changed since (a new
# bundle or a rollback from the Mac) wins. It fails, and the next call tries again, when the name cannot be recorded.
set -euo pipefail

: "${RAG_PARAMETERS:?}"
data=$1
note=$data/index/.bundle-before-daily

parameter() {  # As in start.sh.
  aws ssm get-parameter --name "$RAG_PARAMETERS/$1" --with-decryption --query Parameter.Value --output text
}

put_parameter() {  # put_parameter NAME VALUE, a plain String.
  aws ssm put-parameter --name "$RAG_PARAMETERS/$1" --type String --overwrite --value "$2" >/dev/null
}

if [ -s "$note" ]; then
  before=$(cat "$note")
  named=$(parameter bundle-version)
  served=$(basename "$(readlink "$data/index/current" || echo none)")
  if [ "$named" = "$before" ] && [ "$served" != none ] && [ "$served" != "$named" ]; then
    put_parameter previous-bundle-version "$named"
    put_parameter bundle-version "$served"
  fi
  rm -f "$note"
fi
if [ "${2:-}" = --run-starts ]; then
  parameter bundle-version > "$note"
fi
