#!/bin/sh
# The entrypoint supervises the API and scheduler in one container. It restarts the scheduler if it
# exits while keeping the API process available.
set -eu

api_pid=""
worker_pid=""

# A scheduler that keeps failing waits twice as long each time, up to the maximum. Every start can
# back up the database before a migration, so restarting a broken one at full speed fills the disk.
min_delay=5
max_delay=300
delay=$min_delay
restart_at=0

start_worker() {
    python -m aggregato.worker &
    worker_pid=$!
    worker_started=$(date +%s)
}

shutdown() {
    [ -n "$api_pid" ] && kill -TERM "$api_pid" 2>/dev/null || true
    [ -n "$worker_pid" ] && kill -TERM "$worker_pid" 2>/dev/null || true
    wait $api_pid $worker_pid || true
    exit 0
}
trap shutdown TERM INT

# AGGREGATO_RELOAD is the development overlay's switch (docker/compose.dev.yml), which bind-mounts
# the source over /app/aggregato. Empty or unset in production: a watcher there is overhead, and a
# code change means a new image.
# Trust forwarded scheme/host headers only from the explicitly configured proxy addresses. When a
# trusted proxy reports HTTPS, the API derives Secure session cookies from that request scheme.
uvicorn aggregato.main:app \
    --loop asyncio \
    --host "${AGGREGATO_HOST:-0.0.0.0}" \
    --port "${AGGREGATO_PORT:-8000}" \
    --proxy-headers \
    --forwarded-allow-ips "${AGGREGATO_FORWARDED_ALLOW_IPS:-127.0.0.1}" \
    ${AGGREGATO_RELOAD:+--reload} &
api_pid=$!

start_worker

# Whichever exits first decides: the API exiting is fatal, the scheduler exiting is recoverable.
while true; do
    if ! kill -0 "$api_pid" 2>/dev/null; then
        echo "api process exited; stopping" >&2
        shutdown
    fi
    now=$(date +%s)
    if [ -n "$worker_pid" ] && ! kill -0 "$worker_pid" 2>/dev/null; then
        worker_pid=""
        # One that ran for a while was working, so this is a new problem.
        [ $((now - worker_started)) -lt $max_delay ] || delay=$min_delay
        echo "scheduler exited; restarting in ${delay}s" >&2
        restart_at=$((now + delay))
        delay=$((delay * 2))
        [ $delay -le $max_delay ] || delay=$max_delay
    fi
    if [ -z "$worker_pid" ] && [ "$now" -ge $restart_at ]; then
        start_worker
    fi
    # In the background, because a shell only handles a signal once a foreground command has ended.
    sleep 5 &
    wait $! || true
done
