#!/bin/sh
# Nightly backup: consistent SQLite copy (online backup API) + run metadata, keep the newest 7. Runs in the backup service.
set -eu
SRC=${SAMANVAY_DB:-/data/samanvay.db}
DEST=${BACKUP_DIR:-/backups}
KEEP=${BACKUP_KEEP:-7}
TS=$(date -u +%Y%m%dT%H%M%SZ)
[ -f "$SRC" ] || { echo "backup: no database yet"; exit 0; }
python - "$SRC" "$DEST/samanvay-$TS.db" <<'PY'
import sqlite3, sys
src, dst = sqlite3.connect(sys.argv[1]), sqlite3.connect(sys.argv[2])
src.backup(dst)
dst.close(); src.close()
PY
tar -C "$(dirname "$SRC")" -czf "$DEST/meta-$TS.tar.gz" --exclude='*/input' --exclude='*/evidence' runs 2>/dev/null || true
ls -1t "$DEST"/samanvay-*.db 2>/dev/null | tail -n +$((KEEP + 1)) | xargs -r rm -f
ls -1t "$DEST"/meta-*.tar.gz 2>/dev/null | tail -n +$((KEEP + 1)) | xargs -r rm -f
echo "backup: $DEST/samanvay-$TS.db"
