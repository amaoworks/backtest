#!/bin/sh
set -eu
mkdir -p /data/cache /data/snapshots /data/results /data/uploads /data/failed /data/backup
chown -R backtest:backtest /data
exec runuser -u backtest -- "$@"
