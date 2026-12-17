#!/usr/bin/env bash
set -euo pipefail

usage() {
  cat <<'EOF'
Usage: restore.sh --backup-dir <dir> --target-volume <volume_name> [--allow-overwrite] [--helper-image python:3.12.8-slim-bookworm]
Verifies SHA-256 manifest, SQLite integrity, and Alembic schema revision before restoring into a target volume.
Refuses to restore into a volume mounted by ANY running container.
Refuses to overwrite a non-empty volume unless --allow-overwrite is explicitly passed.
NOTE: Never restore an older budget ledger without reconciling spend incurred after snapshot!
EOF
}

BACKUP_DIR=""
TARGET_VOLUME=""
ALLOW_OVERWRITE=0
EXPECTED_ALEMBIC=""
HELPER_IMAGE="python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --help|-h) usage; exit 0 ;;
    --backup-dir) BACKUP_DIR="$2"; shift 2 ;;
    --target-volume) TARGET_VOLUME="$2"; shift 2 ;;
    --allow-overwrite) ALLOW_OVERWRITE=1; shift ;;
    --expected-alembic-version) EXPECTED_ALEMBIC="$2"; shift 2 ;;
    --helper-image) HELPER_IMAGE="$2"; shift 2 ;;
    *) echo "Unknown arg: $1" >&2; usage; exit 2 ;;
  esac
done

if [[ -z "${BACKUP_DIR}" || -z "${TARGET_VOLUME}" ]]; then
  echo "ERROR: --backup-dir and --target-volume are required" >&2
  exit 2
fi

if [[ ! -f "${BACKUP_DIR}/manifest.json" ]]; then
  echo "ERROR: manifest.json missing in ${BACKUP_DIR}" >&2
  exit 1
fi

# Block restore if ANY running container currently mounts the target volume
ACTIVE_USERS="$(docker ps --filter "volume=${TARGET_VOLUME}" -q || true)"
if [[ -n "${ACTIVE_USERS}" ]]; then
  echo "ERROR: target volume '${TARGET_VOLUME}' is currently mounted by running container(s): ${ACTIVE_USERS}" >&2
  echo "Stop the service first before restoring." >&2
  exit 1
fi

docker volume create "${TARGET_VOLUME}" >/dev/null

docker run --rm -i \
  -e ALLOW_OVERWRITE="${ALLOW_OVERWRITE}" \
  -e EXPECTED_ALEMBIC="${EXPECTED_ALEMBIC}" \
  -v "${BACKUP_DIR}:/backup:ro" \
  -v "${TARGET_VOLUME}:/target:rw" \
  "${HELPER_IMAGE}" \
  python - <<'PY'
import hashlib
import json
import os
import pathlib
import re
import shutil
import sqlite3
import sys

bdir = pathlib.Path("/backup")
tdir = pathlib.Path("/target")
allow = os.environ.get("ALLOW_OVERWRITE") == "1"
expected_alembic = os.environ.get("EXPECTED_ALEMBIC", "").strip()
sha_re = re.compile(r"^[0-9a-f]{64}$")

existing = list(tdir.glob("*.db"))
if existing and not allow:
    print(
        "ERROR: target volume is not empty; pass --allow-overwrite after quiescing service and planning ledger reconciliation.",
        file=sys.stderr,
    )
    sys.exit(1)

manifest = json.loads((bdir / "manifest.json").read_text(encoding="utf-8"))
for req_key in ("format_version", "databases", "alembic_version"):
    if req_key not in manifest:
        print(f"ERROR: invalid manifest.json — missing required field '{req_key}'", file=sys.stderr)
        sys.exit(1)
if not isinstance(manifest["databases"], list):
    print("ERROR: invalid manifest.json — 'databases' must be a list", file=sys.stderr)
    sys.exit(1)
if expected_alembic and str(manifest.get("alembic_version") or "") != expected_alembic:
    print(
        f"ERROR: schema incompatibility — backup alembic_version={manifest.get('alembic_version')!r}, expected={expected_alembic!r}",
        file=sys.stderr,
    )
    sys.exit(1)
for section in ("databases", "extra_files"):
    seen_names = set()
    for item in manifest.get(section, []):
        fname = str(item.get("file", ""))
        if not re.fullmatch(r"[A-Za-z0-9._-]+", fname) or fname in {".", ".."} or fname in seen_names:
            print(f"ERROR: invalid or duplicate filename in manifest: {fname!r}", file=sys.stderr)
            sys.exit(1)
        seen_names.add(fname)
        src_check = bdir / fname
        if src_check.is_symlink():
            print(f"ERROR: symlink forbidden in backup: {fname}", file=sys.stderr)
            sys.exit(1)
        if not sha_re.fullmatch(str(item.get("sha256", ""))):
            print(f"ERROR: invalid sha256 in manifest for {fname}", file=sys.stderr)
            sys.exit(1)

# Ensure target directory is owned by Tommy UID/GID 10001
os.chown(tdir, 10001, 10001)

# Clean stale WAL/SHM files when overwriting
if allow:
    for stale in list(tdir.glob("*.db-wal")) + list(tdir.glob("*.db-shm")):
        stale.unlink(missing_ok=True)

for item in manifest.get("databases", []):
    fname = item["file"]
    src = bdir / fname
    if not src.is_file():
        print(f"MISSING DATABASE IN BACKUP: {fname}", file=sys.stderr)
        sys.exit(1)
    actual_hash = hashlib.sha256(src.read_bytes()).hexdigest()
    if actual_hash != item["sha256"]:
        print(f"CHECKSUM MISMATCH for {fname}", file=sys.stderr)
        sys.exit(1)
    con = sqlite3.connect(f"file:{src}?mode=ro&immutable=1", uri=True)
    try:
        chk = con.execute("PRAGMA integrity_check").fetchone()[0]
    finally:
        con.close()
    if chk != "ok":
        print(f"INTEGRITY FAILED for {fname}: {chk}", file=sys.stderr)
        sys.exit(1)
    dst = tdir / fname
    shutil.copy2(src, dst)
    os.chown(dst, 10001, 10001)
    os.chmod(dst, 0o640)

for item in manifest.get("extra_files", []):
    fname = item["file"]
    src = bdir / fname
    if not src.is_file():
        print(f"MISSING EXTRA FILE IN BACKUP: {fname}", file=sys.stderr)
        sys.exit(1)
    actual_hash = hashlib.sha256(src.read_bytes()).hexdigest()
    if actual_hash != item["sha256"]:
        print(f"CHECKSUM MISMATCH for extra file {fname}", file=sys.stderr)
        sys.exit(1)
    dst = tdir / fname
    shutil.copy2(src, dst)
    os.chown(dst, 10001, 10001)
    os.chmod(dst, 0o640)

ledger = manifest.get("ledger_summary") or {}
if ledger:
    print(f"LEDGER NOTICE (reconcile any post-snapshot spend): {json.dumps(ledger)}")
db_count = len(manifest.get("databases", []))
extra_count = len(manifest.get("extra_files", []))
print(f"Restored and verified {db_count} SQLite databases and {extra_count} extra files (UID/GID 10001:10001).")
PY
