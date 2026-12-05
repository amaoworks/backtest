#!/bin/sh
set -eu
DATA_DIR="${DATA_DIR:-/data}"
BACKUP_ROOT="${BACKUP_ROOT:-/backup}"
STAMP="$(date +%Y%m%d)"
mkdir -p "$BACKUP_ROOT"
if command -v sqlite3 >/dev/null 2>&1; then
  sqlite3 "$DATA_DIR/app.db" ".backup '$BACKUP_ROOT/app-$STAMP.db'"
else
  python3 - "$DATA_DIR/app.db" "$BACKUP_ROOT/app-$STAMP.db" <<'PY'
import sqlite3
import sys

source = sqlite3.connect(sys.argv[1])
target = sqlite3.connect(sys.argv[2])
source.backup(target)
target.close()
source.close()
PY
fi
mkdir -p "$BACKUP_ROOT/$STAMP"
for name in results snapshots uploads; do
  if [ -d "$DATA_DIR/$name" ]; then
    mkdir -p "$BACKUP_ROOT/$STAMP/$name"
    cp -a "$DATA_DIR/$name/." "$BACKUP_ROOT/$STAMP/$name/"
  fi
done
find "$BACKUP_ROOT" -mindepth 1 -maxdepth 1 -mtime +14 -exec rm -rf {} +
