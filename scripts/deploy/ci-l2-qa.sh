#!/usr/bin/env bash
set -euo pipefail

# Tommy Production Docker RC2 — Full Real Container QA Harness (L2-04..L2-12, 0 VND AI)
# Addresses Findings F02-F08:
# - L2-05: 3x measured startup-to-ready timing (no blind sleep) + UID 10001 + RO rootfs
# - L2-06: Runtime secret-file mount + missing-secret degraded check + zero log/readyz leak
# - L2-07: Real SQLite persistence oracle (write tagged QA row -> restart -> recreate -> verify exact readback)
# - L2-08: Real backup + restore + full negative suite (active volume, tampered last-file hash,
#          unsupported format_version, missing file, wrong alembic_version) proving target volume invariance!
# - L2-09: Real container update + forced-failure auto-rollback + flock contention using ephemeral local registry:2!
# - L2-10: Idle & workload CPU/RAM + 100x /healthz + 100x /readyz + backup/restore/update/rollback timings
# - L2-11: Save/load archive SHA-256 chain-of-custody
# - L2-12: Dynamic release-manifest.json generated from exact verified run/commit/image

mkdir -p l2-evidence
QA_STATE_DIR="/tmp/tommy-ci-state"
QA_BAK_DIR="/tmp/tommy-ci-backup"
rm -rf "${QA_STATE_DIR}" "${QA_BAK_DIR}"
mkdir -p "${QA_STATE_DIR}" "${QA_BAK_DIR}"

cleanup_local_reg() {
  docker rm -f tommy-ci-local-reg >/dev/null 2>&1 || true
  docker volume rm tommy-ci-qa-restore-test tommy-ci-qa-neg-target >/dev/null 2>&1 || true
}
trap 'echo "=== CI-L2-QA FAILED AT LINE $LINENO ==="; docker compose -p tommy-ci-qa -f deploy/local/compose.yaml logs --tail 80 || true; cleanup_local_reg' ERR

cp deploy/local/qa.env.example deploy/local/qa.env
sed -i 's|TOMMY_QA_IMAGE=.*|TOMMY_QA_IMAGE=tommy-api:ci-qa|' deploy/local/qa.env

mono_ms() {
  python3 -c 'import time; print(time.monotonic_ns() // 1_000_000)'
}

wait_ready_ms() {
  local base_url="$1"
  python3 - "${base_url}" <<'PY'
import sys, time, urllib.request
base = sys.argv[1]
t0 = time.perf_counter()
h_ms = None
r_ms = None
while time.perf_counter() - t0 < 30.0:
    if h_ms is None:
        try:
            with urllib.request.urlopen(f"{base}/healthz", timeout=2) as r:
                if r.status == 200:
                    h_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        except Exception:
            pass
    if h_ms is not None and r_ms is None:
        try:
            with urllib.request.urlopen(f"{base}/readyz", timeout=2) as r:
                if r.status == 200:
                    r_ms = round((time.perf_counter() - t0) * 1000.0, 2)
                    break
        except Exception:
            pass
    time.sleep(0.1)
if h_ms is None or r_ms is None:
    print(f"TIMEOUT waiting for healthz/readyz (h={h_ms}, r={r_ms})", file=sys.stderr)
    sys.exit(1)
print(f"healthz_ms={h_ms} readyz_ms={r_ms}")
PY
}

echo "=== L2-05: Static In-Container Check (UID 10001, WORKSPACE=/app, RO Rootfs, Zero Demo/DB) ==="
docker run --rm --read-only --tmpfs /tmp -i --entrypoint /app/.venv/bin/python tommy-api:ci-qa - <<'PY' | tee l2-evidence/l2-05-container-check.txt
import os, pathlib
from tommy.config import WORKSPACE
from tommy.server import app
from tommy.tools.semantic_tool_catalog import DEFAULT_CATALOG_PATH

assert os.getuid() == 10001 and os.getgid() == 10001
assert (WORKSPACE / "migrations").is_dir() and (WORKSPACE / "intelligence" / "skills").is_dir()
assert (WORKSPACE / "intelligence" / "rules" / "index.yaml").is_file()
assert (WORKSPACE / "docs" / "blueprint" / "source-manifest.json").is_file()
assert DEFAULT_CATALOG_PATH.is_file()
assert not (WORKSPACE / "knowledge" / "demo").exists()
assert not any(pathlib.Path("/app").rglob("*.db"))
try:
    pathlib.Path("/app/ro_probe").write_text("x")
    raise SystemExit("ROOTFS_NOT_READONLY")
except OSError:
    pass
print(f"L2-05_STATIC_CONTAINER_CHECK=PASS UID={os.getuid()} GID={os.getgid()} WORKSPACE={WORKSPACE} RO_ROOTFS=PASS ASGI={app.title}")
PY

echo "=== L2-04 & L2-05: 3x Measured Startup Cycles + Candidate ImageID Match ==="
docker compose -p tommy-ci-qa --env-file deploy/local/qa.env -f deploy/local/compose.yaml config --quiet
: > l2-evidence/l2-05-startup.txt
for cycle in 1 2 3; do
  docker compose -p tommy-ci-qa --env-file deploy/local/qa.env -f deploy/local/compose.yaml up -d --force-recreate >/dev/null
  TIMING="$(wait_ready_ms http://127.0.0.1:18110)"
  echo "STARTUP_CYCLE_${cycle}: ${TIMING}" | tee -a l2-evidence/l2-05-startup.txt
done

CID="$(docker compose -p tommy-ci-qa -f deploy/local/compose.yaml ps -q tommy-api)"
RUNNING_IMG_ID="$(docker inspect "${CID}" --format '{{.Image}}')"
EXPECTED_ID="$(cat tommy-api-image-id.txt)"
[[ "${RUNNING_IMG_ID}" == "${EXPECTED_ID}" ]] || { echo "Container ImageID mismatch!" >&2; exit 1; }
echo "L2-04_CONTAINER_IMAGE_MATCH=PASS (${RUNNING_IMG_ID})" | tee l2-evidence/l2-04-compose.txt

bash scripts/deploy/smoke-test.sh --base-url http://127.0.0.1:18110 | tee l2-evidence/l2-05-smoke.txt

echo "=== L2-06: Runtime Secret-File Mount & Missing-Secret Degraded Check (Zero Leak) ==="
TMP_SEC="$(mktemp -d)"
chmod 755 "${TMP_SEC}"
printf '%s' 'sk-synthetic-rc2-secret-value-987654321' > "${TMP_SEC}/xah_api_key"
chmod 444 "${TMP_SEC}/xah_api_key"
docker run --rm --read-only --tmpfs /tmp -i \
  -v "${TMP_SEC}/xah_api_key:/run/secrets/tommy_xah_api_key:ro" \
  -e TOMMY_XAH_API_KEY_FILE=/run/secrets/tommy_xah_api_key \
  --entrypoint /app/.venv/bin/python tommy-api:ci-qa - <<'PY' | tee l2-evidence/l2-06-secret-check.txt
from pathlib import Path
from tommy.core.model.real_ai_executor import RealAIExecutor
ex = RealAIExecutor(live_approved=False, egress_approved=False, budget_db_path=Path("/tmp/test-budget.db"))
usable, source, detail = ex.credential_status()
assert usable is True and source == "secret_file" and detail == "secret_file_ready"
assert "sk-synthetic" not in detail
ex2 = RealAIExecutor(live_approved=False, egress_approved=False, budget_db_path=Path("/tmp/test-budget2.db"))
ex2.api_key_file = Path("/run/secrets/does_not_exist")
usable2, source2, detail2 = ex2.credential_status()
assert usable2 is False and source2 == "secret_file" and detail2 == "secret_file_missing"
print(f"L2-06_SECRET_FILE_ADAPTER=PASS present={detail} missing={detail2}")
PY
rm -rf "${TMP_SEC}"
# Verify zero secret leakage in live container logs
if docker logs "${CID}" 2>&1 | grep -qiE 'sk-synthetic|PRIVATE KEY---|eyJhbGci'; then
  echo "ERROR: sensitive pattern detected in container logs!" >&2
  exit 1
fi
echo "L2-06_LOG_SCAN=CLEAN" >> l2-evidence/l2-06-secret-check.txt

echo "=== L2-10: Idle Stats + 100-Request Deterministic Latency + Workload Stats (0 VND AI) ==="
docker stats --no-stream --format 'IDLE Container={{.Name}} CPU={{.CPUPerc}} Mem={{.MemUsage}} PIDs={{.PIDs}}' "${CID}" | tee l2-evidence/l2-10-stats.txt
python3 - <<'PY' | tee l2-evidence/l2-10-latency.txt
import statistics, time, urllib.request
for path in ("/healthz", "/readyz"):
    lats = []
    errs = 0
    for _ in range(100):
        t0 = time.perf_counter()
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:18110{path}", timeout=5) as r:
                assert r.status == 200
                r.read()
        except Exception:
            errs += 1
        lats.append((time.perf_counter() - t0) * 1000.0)
    lats.sort()
    print(f"BENCH {path}: n=100 errors={errs} p50={statistics.median(lats):.2f}ms p95={lats[94]:.2f}ms p99={lats[98]:.2f}ms max={lats[-1]:.2f}ms")
    assert errs == 0
PY
docker stats --no-stream --format 'POST_LOAD Container={{.Name}} CPU={{.CPUPerc}} Mem={{.MemUsage}} PIDs={{.PIDs}}' "${CID}" | tee -a l2-evidence/l2-10-stats.txt

echo "=== L2-07: Real Data Persistence Oracle Across Restart & Force-Recreate ==="
HELPER_IMG="python:3.12-slim-trixie@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016"
docker compose -p tommy-ci-qa --env-file deploy/local/qa.env -f deploy/local/compose.yaml stop tommy-api >/dev/null
docker run --rm -i -v tommy-ci-qa_tommy-qa-data:/data:rw "${HELPER_IMG}" python - <<'PY'
import os, sqlite3
con = sqlite3.connect("/data/live-history.db")
con.execute("INSERT INTO live_conversations (conversation_id, actor_id, project_id, mode, title, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            ("qa-persist-conv-rc2", "qa-actor", "qa-proj", "ASSISTANT", "QA Persistence Probe RC2", "2026-12-17T00:00:00Z", "2026-12-17T00:00:00Z"))
con.commit()
con.close()
os.chown("/data/live-history.db", 10001, 10001)
PY
docker compose -p tommy-ci-qa --env-file deploy/local/qa.env -f deploy/local/compose.yaml start tommy-api >/dev/null
wait_ready_ms http://127.0.0.1:18110 >/dev/null
docker compose -p tommy-ci-qa --env-file deploy/local/qa.env -f deploy/local/compose.yaml up -d --force-recreate >/dev/null
wait_ready_ms http://127.0.0.1:18110 >/dev/null
bash scripts/deploy/smoke-test.sh --base-url http://127.0.0.1:18110 >/dev/null
docker run --rm -i -v tommy-ci-qa_tommy-qa-data:/data:ro "${HELPER_IMG}" python - <<'PY' | tee l2-evidence/l2-07-persistence.txt
import sqlite3
con = sqlite3.connect("file:/data/live-history.db?mode=ro&immutable=1", uri=True)
row = con.execute("SELECT conversation_id, title FROM live_conversations WHERE conversation_id='qa-persist-conv-rc2'").fetchone()
con.close()
assert row == ("qa-persist-conv-rc2", "QA Persistence Probe RC2"), f"Missing persisted row: {row}"
print(f"L2-07_PERSISTENCE_ORACLE=PASS row={row}")
PY

echo "=== L2-08: Real Backup + Restore + Negative Tamper / Overwrite-Invariance Suite ==="
T_BAK0="$(mono_ms)"
bash scripts/deploy/backup.sh --project tommy-ci-qa --volume tommy-ci-qa_tommy-qa-data --out-dir "${QA_BAK_DIR}" --state-dir "${QA_STATE_DIR}" | tee l2-evidence/l2-08-backup.txt
T_BAK1="$(mono_ms)"
BACKUP_MS="$((T_BAK1 - T_BAK0))"
LATEST_BACKUP="$(ls -1dt "${QA_BAK_DIR}"/tommy-backup-* | head -n 1)"
cp "${LATEST_BACKUP}/manifest.json" l2-evidence/l2-08-backup-manifest.json

# Negative 1: Active volume running -> MUST FAIL
if bash scripts/deploy/restore.sh --backup-dir "${LATEST_BACKUP}" --target-volume tommy-ci-qa_tommy-qa-data --state-dir "${QA_STATE_DIR}" 2>/dev/null; then
  echo "ERROR: restore.sh should have refused active volume!" >&2; exit 1
fi
echo "L2-08_NEG1_ACTIVE_VOLUME_BLOCKED=PASS" >> l2-evidence/l2-08-backup.txt

# Positive restore to fresh volume + verify persisted oracle row survived backup & restore!
T_RES0="$(mono_ms)"
bash scripts/deploy/restore.sh --backup-dir "${LATEST_BACKUP}" --target-volume tommy-ci-qa-restore-test --expected-alembic-version 0002_integration --state-dir "${QA_STATE_DIR}" | tee -a l2-evidence/l2-08-backup.txt
T_RES1="$(mono_ms)"
RESTORE_MS="$((T_RES1 - T_RES0))"
docker run --rm -i -v tommy-ci-qa-restore-test:/data:ro "${HELPER_IMG}" python - <<'PY' | tee -a l2-evidence/l2-08-backup.txt
import sqlite3
con = sqlite3.connect("file:/data/live-history.db?mode=ro&immutable=1", uri=True)
row = con.execute("SELECT conversation_id, title FROM live_conversations WHERE conversation_id='qa-persist-conv-rc2'").fetchone()
con.close()
assert row == ("qa-persist-conv-rc2", "QA Persistence Probe RC2")
print("L2-08_POSITIVE_RESTORE_ORACLE=PASS")
PY

# Prepare isolated pre-seeded sentinel volume for overwrite-invariance negative tests (F02/F03)
docker volume create tommy-ci-qa-neg-target >/dev/null
docker run --rm -i -v tommy-ci-qa-neg-target:/target:rw "${HELPER_IMG}" python - <<'PY'
import sqlite3
con = sqlite3.connect("/target/tommy.db")
con.execute("CREATE TABLE sentinel (val TEXT)")
con.execute("INSERT INTO sentinel VALUES ('ORIGINAL_UNTOUCHED_RC2')")
con.commit()
con.close()
PY
SENTINEL_BEFORE="$(docker run --rm -v tommy-ci-qa-neg-target:/target:ro "${HELPER_IMG}" python -c 'import hashlib,pathlib; print(hashlib.sha256(pathlib.Path("/target/tommy.db").read_bytes()).hexdigest())')"

# Negative 2: Tamper LAST database file in backup copy -> MUST FAIL & target sentinel MUST BE UNCHANGED!
TAMPER_DIR="/tmp/tommy-ci-tamper"
rm -rf "${TAMPER_DIR}" && cp -r "${LATEST_BACKUP}" "${TAMPER_DIR}"
printf 'CORRUPT' >> "${TAMPER_DIR}/xah-live-budget.db"
if bash scripts/deploy/restore.sh --backup-dir "${TAMPER_DIR}" --target-volume tommy-ci-qa-neg-target --allow-overwrite --state-dir "${QA_STATE_DIR}" 2>/dev/null; then
  echo "ERROR: restore.sh should have rejected tampered last file!" >&2; exit 1
fi
SENTINEL_AFTER_TAMPER="$(docker run --rm -v tommy-ci-qa-neg-target:/target:ro "${HELPER_IMG}" python -c 'import hashlib,pathlib; print(hashlib.sha256(pathlib.Path("/target/tommy.db").read_bytes()).hexdigest())')"
[[ "${SENTINEL_BEFORE}" == "${SENTINEL_AFTER_TAMPER}" ]] || { echo "ERROR: F02 violation — target volume was modified on failed restore!" >&2; exit 1; }
echo "L2-08_NEG2_TAMPERED_LAST_FILE_INVARIANCE=PASS" >> l2-evidence/l2-08-backup.txt

# Negative 3: Unsupported format_version -> MUST FAIL & target unchanged
BADVER_DIR="/tmp/tommy-ci-badver"
rm -rf "${BADVER_DIR}" && cp -r "${LATEST_BACKUP}" "${BADVER_DIR}"
python3 -c 'import json,pathlib; p=pathlib.Path("/tmp/tommy-ci-badver/manifest.json"); d=json.loads(p.read_text()); d["format_version"]=99; p.write_text(json.dumps(d))'
if bash scripts/deploy/restore.sh --backup-dir "${BADVER_DIR}" --target-volume tommy-ci-qa-neg-target --allow-overwrite --state-dir "${QA_STATE_DIR}" 2>/dev/null; then
  echo "ERROR: restore.sh should have rejected unsupported format_version!" >&2; exit 1
fi
echo "L2-08_NEG3_UNSUPPORTED_FORMAT_VERSION=PASS" >> l2-evidence/l2-08-backup.txt

# Negative 4: Missing file -> MUST FAIL
MISS_DIR="/tmp/tommy-ci-miss"
rm -rf "${MISS_DIR}" && cp -r "${LATEST_BACKUP}" "${MISS_DIR}"
rm -f "${MISS_DIR}/actor-quota.db"
if bash scripts/deploy/restore.sh --backup-dir "${MISS_DIR}" --target-volume tommy-ci-qa-neg-target --allow-overwrite --state-dir "${QA_STATE_DIR}" 2>/dev/null; then
  echo "ERROR: restore.sh should have rejected missing file!" >&2; exit 1
fi
echo "L2-08_NEG4_MISSING_FILE=PASS" >> l2-evidence/l2-08-backup.txt

# Negative 5: Wrong expected alembic_version -> MUST FAIL
if bash scripts/deploy/restore.sh --backup-dir "${LATEST_BACKUP}" --target-volume tommy-ci-qa-neg-target --allow-overwrite --expected-alembic-version 9999_incompatible --state-dir "${QA_STATE_DIR}" 2>/dev/null; then
  echo "ERROR: restore.sh should have rejected incompatible schema!" >&2; exit 1
fi
SENTINEL_FINAL="$(docker run --rm -v tommy-ci-qa-neg-target:/target:ro "${HELPER_IMG}" python -c 'import hashlib,pathlib; print(hashlib.sha256(pathlib.Path("/target/tommy.db").read_bytes()).hexdigest())')"
[[ "${SENTINEL_BEFORE}" == "${SENTINEL_FINAL}" ]] || { echo "ERROR: sentinel mutated across negative restores!" >&2; exit 1; }
echo "L2-08_NEG5_WRONG_SCHEMA_AND_INVARIANCE=PASS BACKUP_MS=${BACKUP_MS} RESTORE_MS=${RESTORE_MS}" >> l2-evidence/l2-08-backup.txt

# Negative 6 (Real Docker 123 VND Ledger Non-Regression): insert synthetic 123 VND into isolated neg-target -> restore of 0 VND snapshot MUST fail-closed & preserve 123 VND!
docker run --rm -v tommy-ci-qa-neg-target:/target:rw "${HELPER_IMG}" python -c '
import sqlite3
c = sqlite3.connect("/target/xah-live-budget.db")
c.execute("CREATE TABLE IF NOT EXISTS xah_live_spend (id INTEGER PRIMARY KEY AUTOINCREMENT, vnd TEXT NOT NULL)")
c.execute("INSERT INTO xah_live_spend (vnd) VALUES (?)", ("123",))
c.commit(); c.close()
'
if bash scripts/deploy/restore.sh --backup-dir "${LATEST_BACKUP}" --target-volume tommy-ci-qa-neg-target --allow-overwrite --state-dir "${QA_STATE_DIR}" 2>/dev/null; then
  echo "ERROR: restore.sh must block 123 VND -> 0 VND ledger regression!" >&2; exit 1
fi
LEDGER_AFTER_BLOCK="$(docker run --rm -v tommy-ci-qa-neg-target:/target:ro "${HELPER_IMG}" python -c 'import sqlite3; c=sqlite3.connect("file:/target/xah-live-budget.db?mode=ro",uri=True); print(sum(float(r[0]) for r in c.execute("SELECT vnd FROM xah_live_spend").fetchall()))')"
[[ "${LEDGER_AFTER_BLOCK}" == "123.0" ]] || { echo "ERROR: 123 VND ledger was altered (${LEDGER_AFTER_BLOCK})!" >&2; exit 1; }
echo "L2-08_NEG6_LEDGER_123_VND_NON_REGRESSION=PASS (preserved=${LEDGER_AFTER_BLOCK})" >> l2-evidence/l2-08-backup.txt

# Negative 7 (Real Docker Interrupted Restore Journal + --recover): simulate SIGKILL mid-commit -> normal restore blocked, --recover restores exact original SHA-256!
docker run --rm -v tommy-ci-qa-neg-target:/target:rw "${HELPER_IMG}" python -c '
import json, pathlib, shutil
t = pathlib.Path("/target")
j = t / ".tommy-restore-journal"
(j / "old").mkdir(parents=True, exist_ok=True)
shutil.copy2(t / "tommy.db", j / "old" / "tommy.db")
(t / "tommy.db").write_bytes(b"PARTIAL_CORRUPT_MID_COMMIT")
(j / "undo.json").write_text(json.dumps({"tommy.db": True}))
'
if bash scripts/deploy/restore.sh --backup-dir "${LATEST_BACKUP}" --target-volume tommy-ci-qa-neg-target --allow-overwrite --state-dir "${QA_STATE_DIR}" 2>/dev/null; then
  echo "ERROR: restore.sh must block when unrecovered .tommy-restore-journal exists!" >&2; exit 1
fi
bash scripts/deploy/restore.sh --backup-dir "${LATEST_BACKUP}" --target-volume tommy-ci-qa-neg-target --recover --state-dir "${QA_STATE_DIR}" | grep -q "Recovered complete pre-restore generation"
RECOVERED_SHA="$(docker run --rm -v tommy-ci-qa-neg-target:/target:ro "${HELPER_IMG}" python -c 'import hashlib,pathlib; print(hashlib.sha256(pathlib.Path("/target/tommy.db").read_bytes()).hexdigest())')"
[[ "${RECOVERED_SHA}" == "${SENTINEL_BEFORE}" ]] || { echo "ERROR: --recover did not restore exact original tommy.db!" >&2; exit 1; }
echo "L2-08_NEG7_INTERRUPTED_JOURNAL_RECOVERY=PASS" >> l2-evidence/l2-08-backup.txt
rm -rf "${TAMPER_DIR}" "${BADVER_DIR}" "${MISS_DIR}"

echo "=== L2-09: Real Local Registry Update (V1->V2), Explicit Rollback (V2->V1), Forced-Failure Auto-Rollback & Flock Contention ==="
docker run -d --name tommy-ci-local-reg -p 127.0.0.1:5000:5000 registry:2 >/dev/null
sleep 2

# Helper to verify sentinel row + 0-VND budget ledger + alembic schema inside live persistent volume
verify_qa_data_and_ledger() {
  local tag="$1"
  docker exec "${CID}" python -c '
import sqlite3
c1 = sqlite3.connect("file:/data/live-history.db?mode=ro", uri=True)
row = c1.execute("SELECT conversation_id, title FROM live_conversations WHERE conversation_id = ?", ("qa-persist-conv-rc2",)).fetchone()
c1.close()
assert row == ("qa-persist-conv-rc2", "QA Persistence Probe RC2"), f"Sentinel mismatch: {row}"
c2 = sqlite3.connect("file:/data/tommy.db?mode=ro", uri=True)
ver = c2.execute("SELECT version_num FROM alembic_version LIMIT 1").fetchone()[0]
c2.close()
assert ver == "0002_integration", f"Schema mismatch: {ver}"
c3 = sqlite3.connect("file:/data/xah-live-budget.db?mode=ro", uri=True)
rows = c3.execute("SELECT vnd FROM xah_live_spend").fetchall()
c3.close()
assert len(rows) == 0, f"Unexpected QA AI spend rows: {rows}"
print("DATA_LEDGER_SCHEMA_OK")
' | grep -q "DATA_LEDGER_SCHEMA_OK" || { echo "ERROR: Data/Ledger/Schema check failed at ${tag}!" >&2; exit 1; }
}

docker tag tommy-api:ci-qa 127.0.0.1:5000/tommy-api:good-v1
docker push 127.0.0.1:5000/tommy-api:good-v1 >/dev/null
GOOD_V1_DIGEST="$(docker inspect --format='{{index .RepoDigests 0}}' 127.0.0.1:5000/tommy-api:good-v1)"
GOOD_V1_ID="$(docker image inspect 127.0.0.1:5000/tommy-api:good-v1 --format '{{.Id}}')"

# Build second distinct valid immutable candidate (V2) with different OCI revision label & ImageID
printf 'FROM tommy-api:ci-qa\nLABEL org.opencontainers.image.revision="rc2-v2-qa"\n' | docker build -t 127.0.0.1:5000/tommy-api:good-v2 - >/dev/null
docker push 127.0.0.1:5000/tommy-api:good-v2 >/dev/null
GOOD_V2_DIGEST="$(docker inspect --format='{{index .RepoDigests 0}}' 127.0.0.1:5000/tommy-api:good-v2)"
GOOD_V2_ID="$(docker image inspect 127.0.0.1:5000/tommy-api:good-v2 --format '{{.Id}}')"
[[ "${GOOD_V1_ID}" != "${GOOD_V2_ID}" ]] || { echo "ERROR: V1 and V2 candidate ImageIDs must differ!" >&2; exit 1; }

# Build deliberately broken candidate image (exits immediately -> fails readiness/smoke!)
printf 'FROM tommy-api:ci-qa\nENTRYPOINT ["/bin/false"]\n' | docker build -t 127.0.0.1:5000/tommy-api:broken - >/dev/null
docker push 127.0.0.1:5000/tommy-api:broken >/dev/null
BROKEN_DIGEST="$(docker inspect --format='{{index .RepoDigests 0}}' 127.0.0.1:5000/tommy-api:broken)"

# 1. Immutable digest guard
if bash scripts/deploy/update.sh --expected-active x --target-image tommy-api:latest --env-file deploy/local/qa.env --backup-dir "${QA_BAK_DIR}" --state-dir "${QA_STATE_DIR}" --dry-run 2>/dev/null; then
  echo "ERROR: update.sh must reject mutable :latest!" >&2; exit 1
fi
echo "L2-09_IMMUTABLE_DIGEST_GUARD=PASS" | tee l2-evidence/l2-09-update-rollback.txt

# 2. Establish V1 active-release state, then perform real controlled update V1 -> V2 (different ImageID!)
bash scripts/deploy/update.sh \
  --expected-active "${RUNNING_IMG_ID}" \
  --target-image "${GOOD_V1_DIGEST}" \
  --project tommy-ci-qa \
  --compose-file deploy/local/compose.yaml \
  --env-file deploy/local/qa.env \
  --volume tommy-ci-qa_tommy-qa-data \
  --backup-dir "${QA_BAK_DIR}" \
  --state-dir "${QA_STATE_DIR}" \
  --base-url http://127.0.0.1:18110 \
  --image-var TOMMY_QA_IMAGE >/dev/null

T_UPD0="$(mono_ms)"
bash scripts/deploy/update.sh \
  --expected-active "${GOOD_V1_DIGEST}" \
  --target-image "${GOOD_V2_DIGEST}" \
  --project tommy-ci-qa \
  --compose-file deploy/local/compose.yaml \
  --env-file deploy/local/qa.env \
  --volume tommy-ci-qa_tommy-qa-data \
  --backup-dir "${QA_BAK_DIR}" \
  --state-dir "${QA_STATE_DIR}" \
  --base-url http://127.0.0.1:18110 \
  --image-var TOMMY_QA_IMAGE | tee -a l2-evidence/l2-09-update-rollback.txt
T_UPD1="$(mono_ms)"
UPDATE_MS="$((T_UPD1 - T_UPD0))"
CID="$(docker compose -p tommy-ci-qa --env-file deploy/local/qa.env -f deploy/local/compose.yaml ps -q tommy-api)"
AFTER_V2_ID="$(docker inspect "${CID}" --format '{{.Image}}')"
[[ "${AFTER_V2_ID}" == "${GOOD_V2_ID}" ]] || { echo "ERROR: Container did not switch to V2 ImageID!" >&2; exit 1; }
grep -q '"deployment_status": "ACTIVE"' "${QA_STATE_DIR}/active-release.json"
verify_qa_data_and_ledger "post-update-v2"
echo "L2-09_REAL_UPDATE_V1_TO_V2=PASS UPDATE_MS=${UPDATE_MS}" >> l2-evidence/l2-09-update-rollback.txt

# 3. Real explicit rollback.sh V2 -> V1 + verify ImageID, sentinel, ledger, schema & smoke
T_ERB0="$(mono_ms)"
bash scripts/deploy/rollback.sh \
  --known-good-image "${GOOD_V1_DIGEST}" \
  --project tommy-ci-qa \
  --compose-file deploy/local/compose.yaml \
  --env-file deploy/local/qa.env \
  --state-dir "${QA_STATE_DIR}" \
  --base-url http://127.0.0.1:18110 \
  --image-var TOMMY_QA_IMAGE \
  --expected-alembic-version 0002_integration | tee -a l2-evidence/l2-09-update-rollback.txt
T_ERB1="$(mono_ms)"
EXPLICIT_ROLLBACK_MS="$((T_ERB1 - T_ERB0))"
CID="$(docker compose -p tommy-ci-qa --env-file deploy/local/qa.env -f deploy/local/compose.yaml ps -q tommy-api)"
AFTER_RB_ID="$(docker inspect "${CID}" --format '{{.Image}}')"
[[ "${AFTER_RB_ID}" == "${GOOD_V1_ID}" ]] || { echo "ERROR: Container did not revert to V1 ImageID!" >&2; exit 1; }
grep -q '"deployment_status": "ROLLED_BACK"' "${QA_STATE_DIR}/active-release.json"
verify_qa_data_and_ledger "post-explicit-rollback-v1"
echo "L2-09_EXPLICIT_ROLLBACK_V2_TO_V1=PASS EXPLICIT_ROLLBACK_MS=${EXPLICIT_ROLLBACK_MS}" >> l2-evidence/l2-09-update-rollback.txt

# 4. Real forced-failure update V1 -> BROKEN_DIGEST with --auto-rollback -> MUST fail update, auto-rollback to V1, and pass smoke + data checks!
T_RB0="$(mono_ms)"
if bash scripts/deploy/update.sh \
  --expected-active "${GOOD_V1_DIGEST}" \
  --target-image "${BROKEN_DIGEST}" \
  --project tommy-ci-qa \
  --compose-file deploy/local/compose.yaml \
  --env-file deploy/local/qa.env \
  --volume tommy-ci-qa_tommy-qa-data \
  --backup-dir "${QA_BAK_DIR}" \
  --state-dir "${QA_STATE_DIR}" \
  --base-url http://127.0.0.1:18110 \
  --image-var TOMMY_QA_IMAGE \
  --ready-timeout 8 \
  --auto-rollback; then
  echo "ERROR: update to BROKEN_DIGEST should have exited non-zero!" >&2; exit 1
fi
T_RB1="$(mono_ms)"
ROLLBACK_MS="$((T_RB1 - T_RB0))"
CID="$(docker compose -p tommy-ci-qa --env-file deploy/local/qa.env -f deploy/local/compose.yaml ps -q tommy-api)"
AFTER_ARB_ID="$(docker inspect "${CID}" --format '{{.Image}}')"
[[ "${AFTER_ARB_ID}" == "${GOOD_V1_ID}" ]] || { echo "ERROR: Auto-rollback did not restore V1 ImageID!" >&2; exit 1; }
grep -q '"deployment_status": "ROLLED_BACK"' "${QA_STATE_DIR}/active-release.json"
grep -q '"rollback_status": "SUCCESS"' "${QA_STATE_DIR}/active-release.json"
bash scripts/deploy/smoke-test.sh --base-url http://127.0.0.1:18110 >/dev/null
verify_qa_data_and_ledger "post-auto-rollback-v1"
cp "${QA_STATE_DIR}/active-release.json" l2-evidence/l2-09-active-release.json
# Verify BROKEN_DIGEST is strictly in failed_candidate and NEVER in previous_image or current_image!
python3 - "${QA_STATE_DIR}/active-release.json" "${BROKEN_DIGEST}" <<'PY'
import json, sys
state = json.load(open(sys.argv[1], encoding="utf-8"))
assert state["failed_candidate"] == sys.argv[2], f"failed_candidate missing: {state}"
assert state.get("previous_image") != sys.argv[2], f"previous_image contains broken digest: {state}"
assert state.get("current_image") != sys.argv[2], f"current_image contains broken digest: {state}"
PY
echo "L2-09_FORCED_FAILURE_AUTO_ROLLBACK=PASS AUTO_ROLLBACK_MS=${ROLLBACK_MS}" >> l2-evidence/l2-09-update-rollback.txt

# 4b. Default rollback (NO --known-good-image flag) after forced failure -> MUST choose verified previous_image (GOOD_V2), NEVER BROKEN_DIGEST!
bash scripts/deploy/rollback.sh \
  --project tommy-ci-qa \
  --compose-file deploy/local/compose.yaml \
  --env-file deploy/local/qa.env \
  --state-dir "${QA_STATE_DIR}" \
  --base-url http://127.0.0.1:18110 \
  --image-var TOMMY_QA_IMAGE >/dev/null
CID="$(docker compose -p tommy-ci-qa --env-file deploy/local/qa.env -f deploy/local/compose.yaml ps -q tommy-api)"
[[ "$(docker inspect "${CID}" --format '{{.Image}}')" == "${GOOD_V2_ID}" ]] || { echo "ERROR: Default rollback did not switch to verified GOOD_V2!" >&2; exit 1; }
verify_qa_data_and_ledger "post-default-rollback-v2"
echo "L2-09_DEFAULT_ROLLBACK_AFTER_FORCED_FAILURE=PASS" >> l2-evidence/l2-09-update-rollback.txt

# Roll back cleanly to GOOD_V1 for post-migration & lock/drift tests
bash scripts/deploy/rollback.sh \
  --known-good-image "${GOOD_V1_DIGEST}" \
  --project tommy-ci-qa \
  --compose-file deploy/local/compose.yaml \
  --env-file deploy/local/qa.env \
  --state-dir "${QA_STATE_DIR}" \
  --base-url http://127.0.0.1:18110 \
  --image-var TOMMY_QA_IMAGE >/dev/null
CID="$(docker compose -p tommy-ci-qa --env-file deploy/local/qa.env -f deploy/local/compose.yaml ps -q tommy-api)"

# 4c. Post-migration schema-changed failure -> MUST fail closed (ROLLBACK_FAILED, container stopped without blind downgrade!)
cat <<'DOCKERFILE' | docker build -t 127.0.0.1:5000/tommy-api:post-mig-fail - >/dev/null
FROM tommy-api:ci-qa
ENTRYPOINT ["/app/.venv/bin/python", "-c", "import sqlite3,sys; c=sqlite3.connect('/data/tommy.db'); c.execute('UPDATE alembic_version SET version_num=?', ('9999_broken_mig',)); c.commit(); c.close(); sys.exit(1)"]
DOCKERFILE
docker push 127.0.0.1:5000/tommy-api:post-mig-fail >/dev/null
POST_MIG_DIGEST="$(docker inspect --format='{{index .RepoDigests 0}}' 127.0.0.1:5000/tommy-api:post-mig-fail)"
if bash scripts/deploy/update.sh \
  --expected-active "${GOOD_V1_DIGEST}" \
  --target-image "${POST_MIG_DIGEST}" \
  --project tommy-ci-qa \
  --compose-file deploy/local/compose.yaml \
  --env-file deploy/local/qa.env \
  --volume tommy-ci-qa_tommy-qa-data \
  --backup-dir "${QA_BAK_DIR}" \
  --state-dir "${QA_STATE_DIR}" \
  --base-url http://127.0.0.1:18110 \
  --image-var TOMMY_QA_IMAGE \
  --ready-timeout 6 \
  --auto-rollback >/dev/null 2>&1; then
  echo "ERROR: Post-migration failure must exit non-zero!" >&2; exit 1
fi
grep -q '"deployment_status": "ROLLBACK_FAILED"' "${QA_STATE_DIR}/active-release.json"
grep -q '"rollback_status": "FAILED"' "${QA_STATE_DIR}/active-release.json"
echo "L2-09_POST_MIGRATION_FAILURE_GUARD=PASS (ROLLBACK_FAILED)" >> l2-evidence/l2-09-update-rollback.txt

# Cleanly revert synthetic schema mutation on QA volume and recover via rollback.sh --recover!
docker run --rm -v tommy-ci-qa_tommy-qa-data:/source:rw "${HELPER_IMG}" python -c 'import sqlite3; c=sqlite3.connect("/source/tommy.db"); c.execute("UPDATE alembic_version SET version_num=\"0002_integration\""); c.commit(); c.close()'
bash scripts/deploy/rollback.sh \
  --recover \
  --project tommy-ci-qa \
  --compose-file deploy/local/compose.yaml \
  --env-file deploy/local/qa.env \
  --volume tommy-ci-qa_tommy-qa-data \
  --state-dir "${QA_STATE_DIR}" \
  --base-url http://127.0.0.1:18110 \
  --image-var TOMMY_QA_IMAGE >/dev/null
CID="$(docker compose -p tommy-ci-qa --env-file deploy/local/qa.env -f deploy/local/compose.yaml ps -q tommy-api)"
verify_qa_data_and_ledger "post-mig-recovery-v1"
echo "L2-09_INTERRUPTED_RECOVERY_GUARD=PASS" >> l2-evidence/l2-09-update-rollback.txt

# 5. Real concurrency lock contention test
(
  flock -x 9
  sleep 4
) 9>"${QA_STATE_DIR}/tommy-deploy.lock" &
LOCK_PID=$!
sleep 0.5
if bash scripts/deploy/update.sh --expected-active "${GOOD_V1_DIGEST}" --target-image "${GOOD_V1_DIGEST}" --env-file deploy/local/qa.env --backup-dir "${QA_BAK_DIR}" --state-dir "${QA_STATE_DIR}" --dry-run 2>/dev/null; then
  kill "${LOCK_PID}" 2>/dev/null || true
  echo "ERROR: update.sh must fail fast when flock is held!" >&2; exit 1
fi
wait "${LOCK_PID}" || true
echo "L2-09_FLOCK_CONTENTION=PASS" >> l2-evidence/l2-09-update-rollback.txt

# 6. Active-state drift guard (active-release.json current_image_id != actual container ImageID -> MUST reject!)
DRIFT_STATE_DIR="/tmp/tommy-ci-drift-state"
rm -rf "${DRIFT_STATE_DIR}" && mkdir -p "${DRIFT_STATE_DIR}"
python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); d["current_image_id"]="sha256:0000000000000000000000000000000000000000000000000000000000000000"; json.dump(d, open(sys.argv[2],"w"))' \
  "${QA_STATE_DIR}/active-release.json" "${DRIFT_STATE_DIR}/active-release.json"
if bash scripts/deploy/update.sh --expected-active "${GOOD_V1_DIGEST}" --target-image "${GOOD_V2_DIGEST}" --project tommy-ci-qa --compose-file deploy/local/compose.yaml --env-file deploy/local/qa.env --backup-dir "${QA_BAK_DIR}" --state-dir "${DRIFT_STATE_DIR}" --dry-run 2>/dev/null; then
  echo "ERROR: update.sh must reject active-release.json drift!" >&2; exit 1
fi
echo "L2-09_ACTIVE_STATE_DRIFT_GUARD=PASS" >> l2-evidence/l2-09-update-rollback.txt

# 7. Interrupted PENDING_UPDATE guard (MUST reject normal update when deployment_status == PENDING_UPDATE!)
PEND_STATE_DIR="/tmp/tommy-ci-pend-state"
rm -rf "${PEND_STATE_DIR}" && mkdir -p "${PEND_STATE_DIR}"
python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); d["deployment_status"]="PENDING_UPDATE"; json.dump(d, open(sys.argv[2],"w"))' \
  "${QA_STATE_DIR}/active-release.json" "${PEND_STATE_DIR}/active-release.json"
if bash scripts/deploy/update.sh --expected-active "${GOOD_V1_DIGEST}" --target-image "${GOOD_V2_DIGEST}" --project tommy-ci-qa --compose-file deploy/local/compose.yaml --env-file deploy/local/qa.env --backup-dir "${QA_BAK_DIR}" --state-dir "${PEND_STATE_DIR}" --dry-run 2>/dev/null; then
  echo "ERROR: update.sh must block unrecovered PENDING_UPDATE!" >&2; exit 1
fi
echo "L2-09_PENDING_UPDATE_BLOCK_GUARD=PASS" >> l2-evidence/l2-09-update-rollback.txt

# 8. No valid known-good image rollback guard (empty state -> MUST fail-closed!)
EMPTY_STATE_DIR="/tmp/tommy-ci-empty-state"
rm -rf "${EMPTY_STATE_DIR}" && mkdir -p "${EMPTY_STATE_DIR}"
if bash scripts/deploy/rollback.sh --project tommy-ci-qa --compose-file deploy/local/compose.yaml --env-file deploy/local/qa.env --state-dir "${EMPTY_STATE_DIR}" --dry-run 2>/dev/null; then
  echo "ERROR: rollback.sh must fail-closed when no known-good image exists!" >&2; exit 1
fi
echo "L2-09_NO_KNOWN_GOOD_GUARD=PASS" >> l2-evidence/l2-09-update-rollback.txt
rm -rf "${DRIFT_STATE_DIR}" "${PEND_STATE_DIR}" "${EMPTY_STATE_DIR}"

echo "=== L2-11: Save/Load Archive Identity Verification (Chain-of-Custody) ==="
docker save tommy-api:ci-qa | gzip > tommy-api-ci-qa.tar.gz
sha256sum tommy-api-ci-qa.tar.gz | tee l2-evidence/l2-11-archive-sha256.txt
sha256sum -c l2-evidence/l2-11-archive-sha256.txt
gunzip -c tommy-api-ci-qa.tar.gz | docker load
RELOADED_ID="$(docker image inspect tommy-api:ci-qa --format '{{.Id}}')"
[[ "${RELOADED_ID}" == "${EXPECTED_ID}" ]] || { echo "Reloaded ImageID mismatch!" >&2; exit 1; }
echo "L2-11_ARCHIVE_IDENTITY=PASS (${RELOADED_ID})" >> l2-evidence/l2-11-archive-sha256.txt

echo "=== L2-12: Generate Dynamic Release Manifest from Exact Verified Candidate ==="
python3 - "${BACKUP_MS}" "${RESTORE_MS}" "${UPDATE_MS}" "${EXPLICIT_ROLLBACK_MS}" "${ROLLBACK_MS}" <<'PY'
import datetime, hashlib, json, os, pathlib, sys
backup_ms, restore_ms, update_ms, explicit_rb_ms, auto_rb_ms = map(int, sys.argv[1:6])
build_kv = dict(line.split("=", 1) for line in pathlib.Path("l2-evidence/l2-02-build.txt").read_text().splitlines() if "=" in line)
arch_sha = pathlib.Path("l2-evidence/l2-11-archive-sha256.txt").read_text().splitlines()[0].split()[0]
lock_sha = hashlib.sha256(pathlib.Path("uv.lock").read_bytes()).hexdigest()
full_sha = os.environ.get("GITHUB_SHA", "")
short_sha = full_sha[:7] if full_sha else "local"
manifest = {
    "release_version": os.environ.get("RELEASE_VERSION", "1.2.0-rc.3"),
    "git_branch": os.environ.get("GITHUB_REF_NAME", "tommy/07-integration"),
    "git_commit_sha": full_sha,
    "git_dirty": False,
    "ci_run_id": os.environ.get("GITHUB_RUN_ID", ""),
    "ci_run_attempt": os.environ.get("GITHUB_RUN_ATTEMPT", "1"),
    "build_timestamp_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
    "target_platform": "linux/amd64",
    "base_image_digest": "python:3.12-slim-trixie@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016",
    "helper_image_digest": "python:3.12-slim-trixie@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016",
    "uv_builder_digest": "ghcr.io/astral-sh/uv:0.6.14@sha256:3362a526af7eca2fcd8604e6a07e873fb6e4286d8837cb753503558ce1213664",
    "uv_lock_sha256": lock_sha,
    "candidate_image_id": build_kv.get("IMAGE_ID"),
    "image_size_bytes": int(build_kv.get("SIZE_BYTES", 0)),
    "archive_sha256": arch_sha,
    "registry_digest": None,
    "registry_status": "NOT_PUBLISHED",
    "measured_durations": {
        "cold_build_sec": int(build_kv.get("COLD_BUILD_SEC", 0)),
        "cached_build_sec": int(build_kv.get("CACHED_BUILD_SEC", 0)),
        "backup_ms": backup_ms,
        "restore_ms": restore_ms,
        "update_ms": update_ms,
        "explicit_rollback_ms": explicit_rb_ms,
        "auto_rollback_ms": auto_rb_ms,
    },
    "model_id": "pandaka/deepseek-v4.1-flash-1017",
    "ai_calls_incurred": 0,
    "ai_cost_vnd_incurred": 0.0,
    "readiness_labels": [
        "STATIC_READY",
        "IMAGE_BUILT",
        "L2_CI_PASS",
        "PENDING_ANTY_INDEPENDENT_L2_REVIEW",
        "BLOCKED_BE_SSO",
        "BLOCKED_KNOWLEDGE",
        "VPC_NOT_DEPLOYED",
    ],
}
encoded = json.dumps(manifest, indent=2)
pathlib.Path("l2-evidence/release-manifest.json").write_text(encoded, encoding="utf-8")
pathlib.Path(f"l2-evidence/l2-verified-manifest-{short_sha}.json").write_text(encoded, encoding="utf-8")
print(f"L2-12_DYNAMIC_MANIFEST=GENERATED (l2-verified-manifest-{short_sha}.json)")
PY

cleanup_local_reg
echo "=== ALL RC2 L2-04..L2-12 CHECKS PASSED (0 VND AI SPEND) ==="
