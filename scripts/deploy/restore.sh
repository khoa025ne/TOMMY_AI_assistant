#!/usr/bin/env bash
set -euo pipefail

usage() {
  cat <<'EOF'
Usage: restore.sh --backup-dir <dir> --target-volume <volume_name> [--allow-overwrite] [--expected-alembic-version <ver>] [--state-dir ./state] [--helper-image <pinned-digest>]
Two-phase staging restore (F02/F03 hardened):
  Phase A validates manifest format_version, cross-section unique filenames, path traversal/symlink/hardlink,
          exact byte sizes, SHA-256 checksums, SQLite integrity_check, and actual DB alembic_version
          BEFORE touching any file in target volume.
  Phase B atomically moves staged files into target volume only after 100% validation passes.
Fail-closed on missing flock, Docker query failure, or running container mounting target volume.
EOF
}

BACKUP_DIR=""
TARGET_VOLUME=""
ALLOW_OVERWRITE=0
EXPECTED_ALEMBIC=""
STATE_DIR="./state"
HELPER_IMAGE="python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --help|-h) usage; exit 0 ;;
    --backup-dir) BACKUP_DIR="$2"; shift 2 ;;
    --target-volume) TARGET_VOLUME="$2"; shift 2 ;;
    --allow-overwrite) ALLOW_OVERWRITE=1; shift ;;
    --expected-alembic-version) EXPECTED_ALEMBIC="$2"; shift 2 ;;
    --state-dir) STATE_DIR="$2"; shift 2 ;;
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

# Fail-closed concurrency lock
if [[ "${TOMMY_DEPLOY_LOCK_HELD:-0}" != "1" ]]; then
  if ! command -v flock >/dev/null 2>&1; then
    echo "ERROR: flock is required for fail-closed concurrency locking" >&2
    exit 1
  fi
  mkdir -p "${STATE_DIR}"
  LOCK_FILE="${STATE_DIR}/tommy-deploy.lock"
  exec 9>"${LOCK_FILE}"
  if ! flock -n 9; then
    echo "ERROR: another Tommy deploy/backup/restore operation holds ${LOCK_FILE}" >&2
    exit 1
  fi
fi

# Fail-closed check: Docker Engine MUST respond cleanly, and ZERO running containers may mount target volume
ACTIVE_USERS="$(docker ps --filter "volume=${TARGET_VOLUME}" -q)"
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

SUPPORTED_FORMAT_VERSIONS = {2}
bdir = pathlib.Path("/backup")
tdir = pathlib.Path("/target")
allow = os.environ.get("ALLOW_OVERWRITE") == "1"
expected_alembic = os.environ.get("EXPECTED_ALEMBIC", "").strip()
sha_re = re.compile(r"^[0-9a-f]{64}$")
name_re = re.compile(r"^[A-Za-z0-9._-]+$")

# =========================================================================
# PHASE A: READ-ONLY VALIDATION (ZERO MUTATIONS TO /target!)
# =========================================================================
existing = list(tdir.glob("*.db"))
if existing and not allow:
    print(
        "ERROR: target volume is not empty; pass --allow-overwrite after quiescing service and planning ledger reconciliation.",
        file=sys.stderr,
    )
    sys.exit(1)

try:
    manifest = json.loads((bdir / "manifest.json").read_text(encoding="utf-8"))
except Exception as exc:
    print(f"ERROR: malformed manifest.json: {exc}", file=sys.stderr)
    sys.exit(1)

if not isinstance(manifest, dict):
    print("ERROR: manifest.json root must be an object", file=sys.stderr)
    sys.exit(1)

for req_key in ("format_version", "databases", "extra_files", "alembic_version"):
    if req_key not in manifest:
        print(f"ERROR: invalid manifest.json — missing required field '{req_key}'", file=sys.stderr)
        sys.exit(1)

if manifest.get("format_version") not in SUPPORTED_FORMAT_VERSIONS:
    print(f"ERROR: unsupported manifest format_version: {manifest.get('format_version')!r}", file=sys.stderr)
    sys.exit(1)

if manifest.get("complete") is not True:
    print("ERROR: backup manifest is missing or not marked complete=true", file=sys.stderr)
    sys.exit(1)

if not isinstance(manifest["databases"], list) or not isinstance(manifest["extra_files"], list):
    print("ERROR: 'databases' and 'extra_files' must be lists", file=sys.stderr)
    sys.exit(1)

# Cross-section uniqueness + path/symlink/hardlink/size/SHA-256 verification for EVERY file BEFORE any write
seen_all: set[str] = set()
db_names: set[str] = set()
verified_dbs: list[tuple[str, pathlib.Path]] = []
verified_extras: list[tuple[str, pathlib.Path]] = []
actual_alembic_version: str | None = None

for section in ("databases", "extra_files"):
    for item in manifest[section]:
        if not isinstance(item, dict):
            print(f"ERROR: invalid entry in manifest.{section}", file=sys.stderr)
            sys.exit(1)
        fname = str(item.get("file", ""))
        if not name_re.fullmatch(fname) or fname in {".", ".."} or fname in seen_all:
            print(f"ERROR: invalid or duplicate filename across manifest: {fname!r}", file=sys.stderr)
            sys.exit(1)
        seen_all.add(fname)

        src = bdir / fname
        if src.is_symlink():
            print(f"ERROR: symlink forbidden in backup: {fname}", file=sys.stderr)
            sys.exit(1)
        if not src.is_file():
            print(f"ERROR: missing file in backup: {fname}", file=sys.stderr)
            sys.exit(1)
        st = src.stat()
        if st.st_nlink > 1:
            print(f"ERROR: anomalous hardlink forbidden in backup: {fname}", file=sys.stderr)
            sys.exit(1)
        expected_bytes = item.get("bytes")
        if not isinstance(expected_bytes, int) or st.st_size != expected_bytes:
            print(f"ERROR: byte size mismatch for {fname}: expected={expected_bytes} actual={st.st_size}", file=sys.stderr)
            sys.exit(1)
        expected_sha = str(item.get("sha256", ""))
        if not sha_re.fullmatch(expected_sha):
            print(f"ERROR: invalid sha256 format in manifest for {fname}", file=sys.stderr)
            sys.exit(1)
        actual_sha = hashlib.sha256(src.read_bytes()).hexdigest()
        if actual_sha != expected_sha:
            print(f"ERROR: CHECKSUM MISMATCH for {fname}", file=sys.stderr)
            sys.exit(1)

        if section == "databases":
            db_names.add(fname)
            con = sqlite3.connect(f"file:{src}?mode=ro&immutable=1", uri=True)
            try:
                chk = con.execute("PRAGMA integrity_check").fetchone()[0]
                if chk != "ok":
                    print(f"ERROR: INTEGRITY FAILED for {fname}: {chk}", file=sys.stderr)
                    sys.exit(1)
                tables = {
                    r[0]
                    for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
                }
                if "alembic_version" in tables:
                    row = con.execute("SELECT version_num FROM alembic_version LIMIT 1").fetchone()
                    if row:
                        actual_alembic_version = str(row[0])
            finally:
                con.close()
            verified_dbs.append((fname, src))
        else:
            verified_extras.append((fname, src))

if "tommy.db" not in db_names:
    print("ERROR: required database 'tommy.db' missing from backup manifest", file=sys.stderr)
    sys.exit(1)

manifest_alembic = str(manifest.get("alembic_version") or "")
if actual_alembic_version != manifest_alembic:
    print(
        f"ERROR: actual tommy.db alembic_version ({actual_alembic_version!r}) does not match manifest ({manifest_alembic!r})",
        file=sys.stderr,
    )
    sys.exit(1)

if expected_alembic and actual_alembic_version != expected_alembic:
    print(
        f"ERROR: schema incompatibility — actual DB alembic_version={actual_alembic_version!r}, expected={expected_alembic!r}",
        file=sys.stderr,
    )
    sys.exit(1)

# =========================================================================
# PHASE B: STAGING & ATOMIC COMMIT (ONLY REACHED IF 100% OF PHASE A PASSED)
# =========================================================================
for old_stage in tdir.glob(".restore_staging_*"):
    if old_stage.is_dir():
        shutil.rmtree(old_stage, ignore_errors=True)
stage_dir = tdir / f".restore_staging_{os.getpid()}"
stage_dir.mkdir(parents=True, exist_ok=True)
try:
    for fname, src in verified_dbs + verified_extras:
        staged = stage_dir / fname
        shutil.copy2(src, staged)
        os.chown(staged, 10001, 10001)
        os.chmod(staged, 0o640)

    os.chown(tdir, 10001, 10001)
    if allow:
        for stale in list(tdir.glob("*.db-wal")) + list(tdir.glob("*.db-shm")):
            stale.unlink(missing_ok=True)

    for fname, _ in verified_dbs + verified_extras:
        os.replace(stage_dir / fname, tdir / fname)
finally:
    shutil.rmtree(stage_dir, ignore_errors=True)

ledger = manifest.get("ledger_summary") or {}
if ledger:
    print(f"LEDGER NOTICE (reconcile any post-snapshot spend): {json.dumps(ledger)}")
print(
    f"Restored and verified {len(verified_dbs)} SQLite databases and {len(verified_extras)} extra files "
    f"(alembic_version={actual_alembic_version}, UID/GID 10001:10001)."
)
PY
