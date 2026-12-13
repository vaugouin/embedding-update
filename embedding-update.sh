#!/bin/bash

# --- Run log on the host (VPS-wide convention, first in sqlite-plex-to-tmdb/sqlite.sh) ---
# `docker run -d --rm` sent the container's output to Docker's log driver, and --rm
# destroyed it on exit: after a crash there was nothing left to read. f_runlogged runs
# the container in the FOREGROUND of a backgrounded block whose output goes to
#   /home/debian/docker/shared_data/logs/<process>/<YYYYMMDD-HHMMSS>.log   (kept 30 days)
#   /home/debian/docker/shared_data/logs/<process>/latest.log              (the last run)
# The last line is "=== <process> exited with status N at <date> ===": the ops dashboard
# of data-monitoring reads it (N > 0 = FAILED). `docker logs -f <name>` still works
# while the container runs; `tail -f .../latest.log` works during and after.
# Usage: f_runlogged <process> <docker run arguments, without -d>
f_runlogged() {
    local process="$1"; shift
    local dir="/home/debian/docker/shared_data/logs/$process"
    local log name="" prev="" arg
    mkdir -p "$dir"
    log="$dir/$(date '+%Y%m%d-%H%M%S').log"
    : > "$log"
    ln -sfn "$log" "$dir/latest.log"
    find "$dir" -maxdepth 1 -type f -name '*.log' -mtime +30 -delete 2>/dev/null
    for arg in "$@"; do [ "$prev" = "--name" ] && name="$arg"; prev="$arg"; done
    {
        trap '' HUP
        echo "=== $process started $(date '+%Y-%m-%d %H:%M:%S') ==="
        # setsid -w: the docker client gets its own session, away from the terminal that
        # launched it. Attached (no -d), it forwards every signal to the container, so a
        # Ctrl+C meant for `docker logs -f` killed the run too (wikidata-crawler, 2026-11-28,
        # status 130 after 35 s). -w waits and keeps the exit status for the last log line.
        setsid -w docker run -e PYTHONUNBUFFERED=1 "$@"
        status=$?
        echo "=== $process exited with status $status at $(date '+%Y-%m-%d %H:%M:%S') ==="
    } >> "$log" 2>&1 < /dev/null &
    disown 2>/dev/null
    # Return once the container exists, so a `docker ps` guard or a `docker logs -f`
    # right after this call sees it (60 s at most).
    if [ -n "$name" ]; then
        for _ in $(seq 1 60); do
            [ -n "$(docker ps -a -q -f name="^${name}$")" ] && break
            sleep 1
        done
    fi
    echo "$process: container started in the background, run log $log"
}

# Switched off by off.sh, back on with on.sh: the flag file CRON_OFF next to this script makes
# every cron tick exit here. The script keeps its name, so the git clone stays clean.
if [ -f "$(dirname "$(readlink -f "$0")")/CRON_OFF" ]; then
    echo "CRON_OFF present: embedding-update switched off (bash on.sh to switch it back on)."
    exit 0
fi

# Ensure ChromaDB is healthy before starting the embedding update. The job
# connects to Chroma at import time and crashes immediately if it is down, so
# recover it first (or skip cleanly rather than emit a traceback).
if ! bash "$HOME/docker/chromadb/chromadb-ensure.sh"; then
    echo "ChromaDB unavailable and could not be recovered — skipping embedding-update run."
    exit 1
fi

# Check if the embedding-update Docker container is running
if [ -n "$(docker ps -q -f name=^embedding-update$)" ]; then
    echo "embedding-update Docker container is already running."
else
    # Start the embedding-update container if it is not running
    # Create shared_data folder if it doesn't exist
    mkdir -p $HOME/docker/shared_data
    cd $HOME/docker/embedding-update
    docker build -t embedding-update-python-app .
    # docker run -it --rm --network="host" --env-file /home/debian/docker/embedding-update/.env --name embedding-update embedding-update-python-app
    f_runlogged embedding-update --rm --network="host" --env-file /home/debian/docker/embedding-update/.env --name embedding-update embedding-update-python-app
    echo "embedding-update Docker container started."

    # Gemini mirror (PROVIDER-INDEP-004, 2026-12-13): once the job above has finished, copy
    # movies, series and topics into movies_gemini768, series_gemini768 and topics_gemini768,
    # embedded by Google's gemini-embedding-2, so the API can resolve names without OpenAI.
    # The mirror reads the OpenAI collections and embeds only what changed (the first run is
    # the full backfill, about 618,000 titles, a few hours). It runs only when the .env holds
    # a GOOGLE_API_KEY, and never twice at once. Same image, CMD overridden, its own run log.
    if grep -q '^GOOGLE_API_KEY=..*' /home/debian/docker/embedding-update/.env 2>/dev/null \
       && [ -z "$(docker ps -q -f name=^embedding-mirror-gemini$)" ]; then
        (
            trap '' HUP
            while [ -n "$(docker ps -q -f name=^embedding-update$)" ]; do sleep 60; done
            f_runlogged embedding-mirror-gemini --rm --network="host" --env-file /home/debian/docker/embedding-update/.env --name embedding-mirror-gemini embedding-update-python-app python embedding-mirror-gemini.py
        ) > /dev/null 2>&1 < /dev/null &
        disown 2>/dev/null
        echo "embedding-mirror-gemini queued: it starts when embedding-update exits."
    fi
fi
