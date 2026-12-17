#!/usr/bin/env bash
set -euo pipefail

usage() {
  cat <<'EOF'
Usage: restore.sh --backup-dir <dir> --target-volume <volume_name> [--allow-overwrite] [--recover] [--expected-alembic-version <ver>] [--state-dir ./state] [--helper-image <pinned-digest>]
Two-phase staging restore (RC3 Gate 1 hardened):
  Phase A validates manifest format_version, complete=true, required 4 runtime DBs, cross-section unique filenames,
          path traversal/symlink/hardlink, exact byte sizes, SHA-256 checksums, SQLite integrity_check,
          actual tommy.db alembic_version, and exact logical budget/quota equality BEFORE touching any live file.
  Phase B publishes a durable undo journal (.tommy-restore-journal) under exclusive .tommy-storage.lock before replacing any live file.
  --recover restores the pre-operation generation; keep the service stopped.
Fail-closed on missing flock, Docker query failure, or running container mounting target volume.
EOF
}

BACKUP_DIR=""
TARGET_VOLUME=""
ALLOW_OVERWRITE=0
RECOVER_ONLY=0
EXPECTED_ALEMBIC=""
STATE_DIR="./state"
HELPER_IMAGE="python:3.12-slim-trixie@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --help|-h) usage; exit 0 ;;
    --backup-dir) BACKUP_DIR="$2"; shift 2 ;;
    --target-volume) TARGET_VOLUME="$2"; shift 2 ;;
    --recover) RECOVER_ONLY=1; shift ;;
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

if [[ "${RECOVER_ONLY}" != "1" && ! -f "${BACKUP_DIR}/manifest.json" ]]; then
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
  -e RECOVER_ONLY="${RECOVER_ONLY}" \
  -e ALLOW_OVERWRITE="${ALLOW_OVERWRITE}" \
  -e EXPECTED_ALEMBIC="${EXPECTED_ALEMBIC}" \
  -v "${BACKUP_DIR}:/backup:ro" \
  -v "${TARGET_VOLUME}:/target:rw" \
  "${HELPER_IMAGE}" \
  python - <<'PY'
import fcntl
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
# Lifetime lock shared by server processes. Even if Docker ps races with
# startup, the exclusive restore lock prevents serving a partial generation.
storage_fd = os.open(tdir / ".tommy-storage.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o660)
fcntl.flock(storage_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
if os.geteuid() == 0:
    os.fchown(storage_fd, 10001, 10001)
os.fchmod(storage_fd, 0o660)

# Publish undo generation before touching live files. Runtime must refuse startup
# while the journal exists. Recovery never consumes the original copies.
journal = tdir / ".tommy-restore-journal"
prep = tdir / ".tommy-restore-prep"
finished = tdir / ".tommy-restore-finished"


def sync_directory(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def sync_file(path):
    with path.open("rb") as fh:
        os.fsync(fh.fileno())


def finish_journal():
    if finished.exists():
        shutil.rmtree(finished)
    os.replace(journal, finished)
    sync_directory(tdir)
    shutil.rmtree(finished)
    sync_directory(tdir)


def recover_journal():
    if not journal.is_dir() or journal.is_symlink():
        raise RuntimeError("invalid restore recovery journal")
    info = json.loads((journal / "undo.json").read_text())
    for name, had_original in info.items():
        if not name_re.fullmatch(name) or name.startswith(".") or type(had_original) is not bool:
            raise RuntimeError("invalid recovery entry")
        dest = tdir / name
        if had_original:
            original = journal / "old" / name
            if not original.is_file() or original.is_symlink():
                raise RuntimeError("missing recovery original")
            tmp = journal / "recover.tmp"
            shutil.copy2(original, tmp)
            st = original.stat()
            os.chown(tmp, st.st_uid, st.st_gid)
            sync_file(tmp)
            os.replace(tmp, dest)
        else:
            dest.unlink(missing_ok=True)
    sync_directory(tdir)
    finish_journal()


if os.environ.get("RECOVER_ONLY") == "1":
    if journal.exists() or journal.is_symlink():
        recover_journal()
        print("Recovered complete pre-restore generation")
    else:
        print("No active restore journal")
    sys.exit(0)
if journal.exists() or journal.is_symlink():
    sys.exit("ERROR: interrupted restore; run --recover before retrying")
if any(tdir.glob(".restore_staging_*")):
    sys.exit("ERROR: legacy staging exists; inspect/recover manually before proceeding")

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
        if (
            not name_re.fullmatch(fname)
            or fname.startswith(".")
            or fname.endswith((".db-wal", ".db-shm", ".lock"))
            or fname in {"server.instance", "manifest.json"}
            or fname in seen_all
        ):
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
            if not fname.endswith(".db"):
                sys.exit("ERROR: database must have .db extension")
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
                if fname == "tommy.db" and "alembic_version" in tables:
                    rows = con.execute("SELECT version_num FROM alembic_version").fetchall()
                    if len(rows) == 1 and rows[0][0]:
                        actual_alembic_version = str(rows[0][0])
            finally:
                con.close()
            verified_dbs.append((fname, src))
        else:
            if fname.endswith(".db"):
                sys.exit("ERROR: database in extra_files")
            verified_extras.append((fname, src))

if "tommy.db" not in db_names:
    print("ERROR: required database 'tommy.db' missing from backup manifest", file=sys.stderr)
    sys.exit(1)

manifest_alembic = str(manifest.get("alembic_version") or "")
if not actual_alembic_version or actual_alembic_version != manifest_alembic:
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

required_dbs = {"tommy.db", "xah-live-budget.db", "actor-quota.db", "live-history.db"}
if not required_dbs.issubset(db_names):
    sys.exit("ERROR: required runtime database missing from manifest")

# Exact logical comparison protects reservations, attempts, day boundaries,
# and quota history, not just cumulative spending.
protected = {"xah-live-budget.db", "model-budget.db", "actor-quota.db"}
sources = dict(verified_dbs)
if existing:
    for name in protected:
        prior = tdir / name
        incoming = sources.get(name)
        if prior.exists() or incoming is not None:
            if incoming is None or not prior.is_file() or prior.is_symlink():
                sys.exit("ERROR: missing existing/incoming budget or quota database")

            def logical_dump(path):
                con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
                try:
                    if con.execute("PRAGMA integrity_check").fetchone() != ("ok",):
                        raise RuntimeError("ledger integrity failure")
                    return tuple(con.iterdump())
                finally:
                    con.close()

            if logical_dump(prior) != logical_dump(incoming):
                sys.exit("ERROR: budget/quota reconciliation required; refusing overwrite")
    if set(p.name for p in existing) - db_names:
        sys.exit("ERROR: existing database absent from backup manifest")

checksums = {item["file"]: item["sha256"] for section in ("databases", "extra_files") for item in manifest[section]}
files = verified_dbs + verified_extras
affected = {name for name, _ in files}
for name, _ in verified_dbs:
    affected.update((name + "-wal", name + "-shm"))
for name in affected:
    dest = tdir / name
    if dest.is_symlink() or (dest.exists() and (not dest.is_file() or dest.stat().st_nlink != 1)):
        sys.exit("ERROR: unsafe existing target entry")
if prep.exists():
    shutil.rmtree(prep)
prep.mkdir(mode=0o700)
(prep / "old").mkdir()
(prep / "new").mkdir()
undo = {}
for name in sorted(affected):
    dest = tdir / name
    undo[name] = dest.exists()
    if undo[name]:
        old = prep / "old" / name
        shutil.copy2(dest, old)
        st = dest.stat()
        os.chown(old, st.st_uid, st.st_gid)
        sync_file(old)
for name, source in files:
    staged = prep / "new" / name
    shutil.copy2(source, staged)
    if hashlib.sha256(staged.read_bytes()).hexdigest() != checksums[name]:
        raise RuntimeError("staging verification failed")
    os.chown(staged, 10001, 10001)
    os.chmod(staged, 0o640)
    sync_file(staged)
(prep / "undo.json").write_text(json.dumps(undo))
sync_file(prep / "undo.json")
sync_directory(prep / "old")
sync_directory(prep / "new")
sync_directory(prep)
os.chown(tdir, 10001, 10001)
os.replace(prep, journal)
sync_directory(tdir)
# On exception or process death the durable journal remains.
for name in sorted(affected - {name for name, _ in files}):
    (tdir / name).unlink(missing_ok=True)
for name, _ in files:
    os.replace(journal / "new" / name, tdir / name)
sync_directory(tdir)
finish_journal()
print(f"Restored {len(verified_dbs)} databases and {len(verified_extras)} files; schema={actual_alembic_version}.")
PY
