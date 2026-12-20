#!/bin/bash
# Exits 0 while the daily run (daily.sh) is going, which stops the API on purpose: the heartbeat then checks the pages
# and not the API, and a restart sent from outside or a retried start waits for the run, which restarts the site itself
# when it ends. daily.sh writes its process ID here, adds "restarting" while it starts the site again (so start.sh
# lets that one start through, with --not-restarting), and removes the file once the site is back. A run killed
# outright leaves an ID that no longer runs, which counts as no run.
read -r pid phase 2>/dev/null < "${RAG_DAILY_PID_FILE:-/run/rag-daily.pid}" || exit 1
[ -n "$pid" ] && kill -0 "$pid" 2>/dev/null || exit 1
[ "${1:-}" != --not-restarting ] || [ "$phase" != restarting ]
