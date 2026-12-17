#!/usr/bin/env bash
set -euo pipefail

usage() {
  cat <<'EOF'
Usage: backup.sh --project <compose_project> --volume <volume_name> --out-dir <dir> [--helper-image python:3.12.8-slim-bookworm]
Creates a consistent SQLite snapshot (online backup API + integrity_check) + non-db metadata +
Alembic schema revision + budget ledger metadata + SHA-256 manifest from the Tommy persistent volume.
Never touches RoadGuard BE or runs `compose down -v`.
EOF
}

PROJECT="tommy"
VOLUME="tommy_tommy-data"
OUT_DIR=""
HELPER_IMAGE="python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --help|-h) usage; exit 0 ;;
    --project) PROJECT="$2"; shift 2 ;;
    --volume) VOLUME="$2"; shift 2 ;;
    --out-dir) OUT_DIR="$2"; shift 2 ;;
    --helper-image) HELPER_IMAGE="$2"; shift 2 ;;
    *) echo "Unknown arg: $1" >&2; usage; exit 2 ;;
  esac
done

if [[ -z "${OUT_DIR}" ]]; then
  echo "ERROR: --out-dir is required" >&2
  exit 2
fi

TIMESTAMP="$(date -u +%Y%m%dT%H%M%SZ)"
TARGET_DIR="${OUT_DIR%/}/tommy-backup-${PROJECT}-${TIMESTAMP}"
mkdir -p "${TARGET_DIR}"
chmod 700 "${TARGET_DIR}"

docker run --rm -i \
  -e BACKUP_PROJECT="${PROJECT}" \
  -e BACKUP_TIMESTAMP="${TIMESTAMP}" \
  -v "${VOLUME}:/source:ro" \
  -v "${TARGET_DIR}:/backup:rw" \
  "${HELPER_IMAGE}" \
  python - <<'PY'
import hashlib
import json
import os
import pathlib
import shutil
import sqlite3
import sys

src = pathlib.Path("/source")
dst = pathlib.Path("/backup")
skip_suffixes = (".db-wal", ".db-shm", ".lock")
skip_names = {"server.instance", "server.lock"}

manifest = {
    "format_version": 2,
    "project": os.environ.get("BACKUP_PROJECT", "tommy"),
    "created_at_utc": os.environ.get("BACKUP_TIMESTAMP", ""),
    "volume_uid": src.stat().st_uid,
    "volume_gid": src.stat().st_gid,
    "alembic_version": None,
    "ledger_summary": {},
    "databases": [],
    "extra_files": [],
}

work_dir = pathlib.Path("/tmp/tommy-bak-work")
work_dir.mkdir(parents=True, exist_ok=True)

for db in sorted(src.glob("*.db")):
    # Copy DB + WAL/SHM sidecars into writable /tmp so SQLite can replay WAL cleanly without writing to /source:ro
    wdb = work_dir / db.name
    shutil.copy2(db, wdb)
    for sidecar in ("-wal", "-shm"):
        sc = src / f"{db.name}{sidecar}"
        if sc.is_file():
            shutil.copy2(sc, work_dir / sc.name)

    out = dst / db.name
    scon = sqlite3.connect(str(wdb))
    dcon = sqlite3.connect(str(out))
    try:
        with dcon:
            scon.backup(dcon)
        check = dcon.execute("PRAGMA integrity_check").fetchone()[0]
        if check != "ok":
            print(f"INTEGRITY FAILED for {db.name}: {check}", file=sys.stderr)
            sys.exit(1)

        tables = {
            r[0]
            for r in dcon.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        if "alembic_version" in tables:
            row = dcon.execute("SELECT version_num FROM alembic_version LIMIT 1").fetchone()
            if row:
                manifest["alembic_version"] = str(row[0])
        if "xah_live_spend" in tables:
            rows = dcon.execute("SELECT vnd FROM xah_live_spend").fetchall()
            manifest["ledger_summary"][db.name] = {
                "rows": len(rows),
                "total_vnd": round(sum(float(r[0]) for r in rows), 4),
            }
    finally:
        scon.close()
        dcon.close()

    digest = hashlib.sha256(out.read_bytes()).hexdigest()
    manifest["databases"].append(
        {
            "file": db.name,
            "bytes": out.stat().st_size,
            "sha256": digest,
            "integrity": "ok",
        }
    )

# Preserve non-.db persistent metadata files (skip WAL/SHM/locks)
for entry in sorted(src.iterdir()):
    if not entry.is_file():
        continue
    if entry.name.endswith(".db") or entry.name.endswith(skip_suffixes) or entry.name in skip_names:
        continue
    out = dst / entry.name
    shutil.copy2(entry, out)
    digest = hashlib.sha256(out.read_bytes()).hexdigest()
    manifest["extra_files"].append(
        {
            "file": entry.name,
            "bytes": out.stat().st_size,
            "sha256": digest,
        }
    )

(dst / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
db_count = len(manifest["databases"])
extra_count = len(manifest["extra_files"])
print(f"Backed up {db_count} SQLite databases and {extra_count} extra files cleanly.")
PY

echo "Backup completed: ${TARGET_DIR}"
