#!/bin/bash
set -euo pipefail

pids=()
stop_services() {
  if ((${#pids[@]})); then
    kill -TERM "${pids[@]}" 2>/dev/null || true
    wait
  fi
}
trap stop_services EXIT
trap 'exit 0' INT TERM

/app/.venv/bin/uvicorn backtest.api.main:app --host 127.0.0.1 --port 8000 --proxy-headers &
api_pid=$!
pids+=("$api_pid")

# Uvicorn listens only after the API has finished database migrations.
deadline=$((SECONDS + 60))
until ( : >/dev/tcp/127.0.0.1/8000 ) 2>/dev/null; do
  if ! kill -0 "$api_pid" 2>/dev/null || (( SECONDS >= deadline )); then
    echo "API failed to start." >&2
    exit 1
  fi
  sleep 1
done

/app/.venv/bin/python -m backtest.jobs.worker &
pids+=("$!")
caddy run --config /etc/caddy/Caddyfile --adapter caddyfile &
pids+=("$!")

while true; do
  for pid in "${pids[@]}"; do
    if ! kill -0 "$pid" 2>/dev/null; then
      echo "An application process exited. Stopping the container." >&2
      exit 1
    fi
  done
  sleep 1
done
