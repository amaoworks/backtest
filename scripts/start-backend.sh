#!/bin/sh
set -eu
mkdir -p /data/cache /data/snapshots /data/results /data/uploads /data/failed /data/backup
chown -R backtest:backtest /data
export HOME=/home/backtest
exec setpriv --reuid=backtest --regid=backtest --init-groups -- "$@"
