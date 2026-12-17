#!/usr/bin/env bash
set -euo pipefail

usage() {
  cat <<'EOF'
Usage: restore.sh --backup-dir <dir> --target-volume <volume_name> [--allow-overwrite] [--expected-alembic-version <ver>] [--allow-ledger-regression --reconciliation-note <text>] [--recover] [--state-dir ./state] [--helper-image <pinned-digest>]
Transactional journaled restore (RC3 P0 hardened):
  Phase A (read-only): validates manifest format_version=2, complete=true, required DBs (tommy.db, xah-live-budget.db),
          cross-section unique filenames, symlink/hardlink bans, exact byte sizes, SHA-256, SQLite integrity_check,
          tommy.db actual alembic_version, AI budget ledger non-regression, and free disk space BEFORE mutating /target.
  Phase B (journaled commit): stages files, backs up existing /target to .restore_prev_<txid>, writes fsync'd
          restore.journal.json (state=COMMITTING), commits files, and auto-reverts all files on any mid-commit error.
  Recovery (--recover): recovers an interrupted restore.journal.json from .restore_prev_<txid> so partial state is never used.
Fail-closed on missing flock, Docker query failure, or running container mounting target volume.
EOF
}

BACKUP_DIR=""
TARGET_VOLUME=""
ALLOW_OVERWRITE=0
EXPECTED_ALEMBIC=""
ALLOW_LEDGER_REGRESSION=0
RECONCILIATION_NOTE=""
RECOVER_ONLY=0
STATE_DIR="./state"
HELPER_IMAGE="python:3.12-slim-trixie@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --help|-h) usage; exit 0 ;;
    --backup-dir) BACKUP_DIR="$2"; shift 2 ;;
    --target-volume) TARGET_VOLUME="$2"; shift 2 ;;
    --allow-overwrite) ALLOW_OVERWRITE=1; shift ;;
    --expected-alembic-version) EXPECTED_ALEMBIC="$2"; shift 2 ;;
    --allow-ledger-regression) ALLOW_LEDGER_REGRESSION=1; shift ;;
    --reconciliation-note) RECONCILIATION_NOTE="$2"; shift 2 ;;
    --recover) RECOVER_ONLY=1; shift ;;
    --state-dir) STATE_DIR="$2"; shift 2 ;;
    --helper-image) HELPER_IMAGE="$2"; shift 2 ;;
    *) echo "Unknown arg: $1" >&2; usage; exit 2 ;;
  esac
done

if [[ -z "${TARGET_VOLUME}" ]]; then
  echo "ERROR: --target-volume is required" >&2
  exit 2
fi

if [[ "${RECOVER_ONLY}" != "1" ]]; then
  if [[ -z "${BACKUP_DIR}" ]]; then
    echo "ERROR: --backup-dir is required (unless --recover is set)" >&2
    exit 2
  fi
  if [[ ! -f "${BACKUP_DIR}/manifest.json" ]]; then
    echo "ERROR: manifest.json missing in ${BACKUP_DIR}" >&2
    exit 1
  fi
fi

if [[ "${ALLOW_LEDGER_REGRESSION}" == "1" && -z "${RECONCILIATION_NOTE}" ]]; then
  echo "ERROR: --allow-ledger-regression requires --reconciliation-note explaining post-snapshot spend reconciliation" >&2
  exit 2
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

MOUNT_ARGS=(-v "${TARGET_VOLUME}:/target:rw")
if [[ -n "${BACKUP_DIR}" ]]; then
  MOUNT_ARGS+=(-v "${BACKUP_DIR}:/backup:ro")
fi

docker run --rm -i \
  -e ALLOW_OVERWRITE="${ALLOW_OVERWRITE}" \
  -e EXPECTED_ALEMBIC="${EXPECTED_ALEMBIC}" \
  -e ALLOW_LEDGER_REGRESSION="${ALLOW_LEDGER_REGRESSION}" \
  -e RECONCILIATION_NOTE="${RECONCILIATION_NOTE}" \
  -e RECOVER_ONLY="${RECOVER_ONLY}" \
  "${MOUNT_ARGS[@]}" \
  "${HELPER_IMAGE}" \
  python - <<'PY'
import datetime
import hashlib
import json
import os
import pathlib
import re
import shutil
import sqlite3
import sys

SUPPORTED_FORMAT_VERSIONS = {2}
REQUIRED_DBS = {"tommy.db", "xah-live-budget.db"}
bdir = pathlib.Path("/backup")
tdir = pathlib.Path("/target")
journal_path = tdir / "restore.journal.json"
allow = os.environ.get("ALLOW_OVERWRITE") == "1"
expected_alembic = os.environ.get("EXPECTED_ALEMBIC", "").strip()
allow_ledger_regression = os.environ.get("ALLOW_LEDGER_REGRESSION") == "1"
reconciliation_note = os.environ.get("RECONCILIATION_NOTE", "").strip()
recover_only = os.environ.get("RECOVER_ONLY") == "1"
fail_commit_idx_raw = os.environ.get("TOMMY_TEST_FAIL_ON_COMMIT_INDEX", "").strip()
fail_commit_idx = int(fail_commit_idx_raw) if fail_commit_idx_raw.isdigit() else -1
min_free_override_raw = os.environ.get("TOMMY_TEST_MIN_FREE_BYTES", "").strip()
sha_re = re.compile(r"^[0-9a-f]{64}$")
name_re = re.compile(r"^[A-Za-z0-9._-]+$")


def _fsync_file(path: pathlib.Path) -> None:
    with open(path, "r+b") as fh:
        os.fsync(fh.fileno())


def _fsync_dir(path: pathlib.Path) -> None:
    if hasattr(os, "O_RDONLY"):
        try:
            fd = os.open(str(path), os.O_RDONLY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        except OSError:
            pass


def _write_journal_atomic(payload: dict) -> None:
    tmp = tdir / f"restore.journal.json.tmp.{os.getpid()}"
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(json.dumps(payload, indent=2))
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, journal_path)
    _fsync_dir(tdir)


def _read_ledger_totals(db_path: pathlib.Path, *, immutable: bool = False) -> tuple[int, float]:
    uri = f"file:{db_path}?mode=ro" + ("&immutable=1" if immutable else "")
    con = sqlite3.connect(uri, uri=True, timeout=10.0)
    try:
        chk = con.execute("PRAGMA integrity_check").fetchone()[0]
        if chk != "ok":
            raise RuntimeError(f"ledger integrity_check failed: {chk}")
        tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        if "xah_live_spend" not in tables:
            return 0, 0.0
        rows = con.execute("SELECT vnd FROM xah_live_spend").fetchall()
        return len(rows), round(sum(float(r[0]) for r in rows), 4)
    finally:
        con.close()


def _recover_from_journal() -> bool:
    if not journal_path.is_file():
        return False
    j = json.loads(journal_path.read_text(encoding="utf-8"))
    state = j.get("state")
    prev_name = str(j.get("prev_dir") or "")
    stage_name = str(j.get("stage_dir") or "")
    prev_dir = tdir / prev_name if prev_name else None
    stage_dir = tdir / stage_name if stage_name else None

    if state == "COMMITTING":
        if not prev_dir or not prev_dir.is_dir():
            print("CRITICAL: Interrupted restore.journal.json found without prev_dir; manual intervention required!", file=sys.stderr)
            sys.exit(2)
        for pfile in sorted(prev_dir.iterdir()):
            if pfile.is_file() and not pfile.is_symlink():
                os.replace(pfile, tdir / pfile.name)
        for added in j.get("added_files", []):
            if name_re.fullmatch(str(added)):
                (tdir / str(added)).unlink(missing_ok=True)
        _fsync_dir(tdir)
        print(f"RECOVERED interrupted restore txid={j.get('txid')} back to pre-restore snapshot.")
    if prev_dir and prev_dir.is_dir():
        shutil.rmtree(prev_dir, ignore_errors=True)
    if stage_dir and stage_dir.is_dir():
        shutil.rmtree(stage_dir, ignore_errors=True)
    journal_path.unlink(missing_ok=True)
    _fsync_dir(tdir)
    return True


# =========================================================================
# RECOVERY MODE OR INTERRUPTED JOURNAL CHECK
# =========================================================================
if recover_only:
    recovered = _recover_from_journal()
    print("RECOVERY_OK" if recovered else "NO_PENDING_JOURNAL")
    sys.exit(0)

if journal_path.is_file():
    print("ERROR: Unrecovered restore.journal.json detected in target volume! Run with --recover first.", file=sys.stderr)
    sys.exit(1)

# =========================================================================
# PHASE A: READ-ONLY VALIDATION (ZERO MUTATIONS TO /target!)
# =========================================================================
existing_dbs = list(tdir.glob("*.db"))
if existing_dbs and not allow:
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

for req_key in ("format_version", "databases", "extra_files", "alembic_version", "complete"):
    if req_key not in manifest:
        print(f"ERROR: invalid manifest.json — missing required field '{req_key}'", file=sys.stderr)
        sys.exit(1)

if manifest.get("format_version") not in SUPPORTED_FORMAT_VERSIONS:
    print(f"ERROR: unsupported manifest format_version: {manifest.get('format_version')!r}", file=sys.stderr)
    sys.exit(1)

if manifest.get("complete") is not True:
    print("ERROR: backup manifest is not marked complete=true", file=sys.stderr)
    sys.exit(1)

if not isinstance(manifest["databases"], list) or not isinstance(manifest["extra_files"], list):
    print("ERROR: 'databases' and 'extra_files' must be lists", file=sys.stderr)
    sys.exit(1)

seen_all: set[str] = set()
db_names: set[str] = set()
verified_dbs: list[tuple[str, pathlib.Path, str]] = []
verified_extras: list[tuple[str, pathlib.Path, str]] = []
actual_alembic_version: str | None = None
total_restore_bytes = 0

for section in ("databases", "extra_files"):
    for item in manifest[section]:
        if not isinstance(item, dict):
            print(f"ERROR: invalid entry in manifest.{section}", file=sys.stderr)
            sys.exit(1)
        fname = str(item.get("file", ""))
        if not name_re.fullmatch(fname) or fname in {".", "..", "restore.journal.json"} or fname in seen_all:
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
        total_restore_bytes += st.st_size

        if section == "databases":
            db_names.add(fname)
            con = sqlite3.connect(f"file:{src}?mode=ro&immutable=1", uri=True)
            try:
                chk = con.execute("PRAGMA integrity_check").fetchone()[0]
                if chk != "ok":
                    print(f"ERROR: INTEGRITY FAILED for {fname}: {chk}", file=sys.stderr)
                    sys.exit(1)
                # Read alembic_version strictly from tommy.db ONLY
                if fname == "tommy.db":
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
            verified_dbs.append((fname, src, actual_sha))
        else:
            verified_extras.append((fname, src, actual_sha))

missing_required = sorted(REQUIRED_DBS - db_names)
if missing_required:
    print(f"ERROR: required database(s) missing from backup manifest: {missing_required}", file=sys.stderr)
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

# AI Budget Ledger Non-Regression Guard (P0: never silently lose recorded AI spend!)
target_ledger = tdir / "xah-live-budget.db"
backup_ledger = bdir / "xah-live-budget.db"
try:
    bak_rows, bak_vnd = _read_ledger_totals(backup_ledger, immutable=True)
except Exception as exc:
    print(f"ERROR: cannot verify backup AI budget ledger: {exc}", file=sys.stderr)
    sys.exit(1)

if target_ledger.is_file():
    try:
        cur_rows, cur_vnd = _read_ledger_totals(target_ledger, immutable=False)
    except Exception as exc:
        print(f"ERROR: fail-closed — cannot verify existing target AI budget ledger: {exc}", file=sys.stderr)
        sys.exit(1)
    if bak_vnd < cur_vnd or bak_rows < cur_rows:
        if not allow_ledger_regression:
            print(
                f"ERROR: AI BUDGET LEDGER REGRESSION BLOCKED — backup ({bak_rows} rows, {bak_vnd} VND) "
                f"is older than current target ({cur_rows} rows, {cur_vnd} VND). "
                "Refusing to erase recorded AI spend without --allow-ledger-regression + --reconciliation-note.",
                file=sys.stderr,
            )
            sys.exit(1)
        print(
            f"LEDGER REGRESSION ACKNOWLEDGED ({reconciliation_note}): "
            f"target=({cur_rows} rows, {cur_vnd} VND) -> backup=({bak_rows} rows, {bak_vnd} VND)"
        )

# Free Disk Space Pre-Check (ENOSPC guard: need space for staging + prev snapshot + buffer)
required_free = int(min_free_override_raw) if min_free_override_raw.isdigit() else (total_restore_bytes * 3 + 4 * 1024 * 1024)
actual_free = shutil.disk_usage(tdir).free
if actual_free < required_free:
    print(
        f"ERROR: insufficient disk space on target volume (free={actual_free} bytes, required={required_free} bytes)",
        file=sys.stderr,
    )
    sys.exit(1)

# =========================================================================
# PHASE B: JOURNALED STAGING, PRE-SWAP BACKUP & TRANSACTIONAL COMMIT
# =========================================================================
txid = f"{datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%SZ')}_{os.getpid()}"
stage_dir = tdir / f".restore_stage_{txid}"
prev_dir = tdir / f".restore_prev_{txid}"
stage_dir.mkdir(parents=True, exist_ok=True)
prev_dir.mkdir(parents=True, exist_ok=True)

all_items = verified_dbs + verified_extras
existing_names = {p.name for p in tdir.iterdir() if p.is_file() and not p.name.startswith("restore.journal")}
added_files = [fname for fname, _, _ in all_items if fname not in existing_names]

try:
    # 1. Copy & verify all incoming files inside stage_dir
    for fname, src, expected_sha in all_items:
        staged = stage_dir / fname
        shutil.copy2(src, staged)
        _fsync_file(staged)
        if hashlib.sha256(staged.read_bytes()).hexdigest() != expected_sha:
            raise RuntimeError(f"Staged copy checksum mismatch for {fname}")
        os.chown(staged, 10001, 10001)
        os.chmod(staged, 0o640)
    _fsync_dir(stage_dir)

    # 2. Preserve current target files into prev_dir for full rollback on mid-commit failure
    for fname, _, _ in all_items:
        cur = tdir / fname
        if cur.is_file() and not cur.is_symlink():
            shutil.copy2(cur, prev_dir / fname)
            _fsync_file(prev_dir / fname)
    _fsync_dir(prev_dir)

    # 3. Write fsync'd journal (state=COMMITTING) BEFORE mutating any target file
    _write_journal_atomic(
        {
            "txid": txid,
            "state": "COMMITTING",
            "prev_dir": prev_dir.name,
            "stage_dir": stage_dir.name,
            "files": [fname for fname, _, _ in all_items],
            "added_files": added_files,
            "alembic_version": actual_alembic_version,
        }
    )

    os.chown(tdir, 10001, 10001)
    if allow:
        for stale in list(tdir.glob("*.db-wal")) + list(tdir.glob("*.db-shm")):
            stale.unlink(missing_ok=True)

    # 4. Transactional commit with automatic rollback on ANY I/O error
    for idx, (fname, _, _) in enumerate(all_items):
        if fail_commit_idx >= 0 and idx == fail_commit_idx:
            raise OSError(f"Simulated mid-commit I/O failure at file index {idx} ({fname})")
        os.replace(stage_dir / fname, tdir / fname)
    _fsync_dir(tdir)

    # 5. Commit complete -> remove journal & temp dirs
    journal_path.unlink(missing_ok=True)
    shutil.rmtree(stage_dir, ignore_errors=True)
    shutil.rmtree(prev_dir, ignore_errors=True)
    _fsync_dir(tdir)
except Exception as exc:
    print(f"ERROR: Mid-commit failure ({exc}) — rolling back target volume from {prev_dir.name}!", file=sys.stderr)
    try:
        if prev_dir.is_dir():
            for pfile in sorted(prev_dir.iterdir()):
                if pfile.is_file() and not pfile.is_symlink():
                    os.replace(pfile, tdir / pfile.name)
        for added in added_files:
            (tdir / added).unlink(missing_ok=True)
        _fsync_dir(tdir)
        journal_path.unlink(missing_ok=True)
        shutil.rmtree(stage_dir, ignore_errors=True)
        shutil.rmtree(prev_dir, ignore_errors=True)
        _fsync_dir(tdir)
    except Exception as rb_exc:
        print(f"CRITICAL: Auto-rollback failed ({rb_exc}); restore.journal.json kept for --recover!", file=sys.stderr)
    sys.exit(1)

ledger = manifest.get("ledger_summary") or {}
if ledger:
    print(f"LEDGER NOTICE (reconcile any post-snapshot spend): {json.dumps(ledger)}")
print(
    f"Restored and verified {len(verified_dbs)} SQLite databases and {len(verified_extras)} extra files "
    f"(alembic_version={actual_alembic_version}, UID/GID 10001:10001, txid={txid})."
)
PY
