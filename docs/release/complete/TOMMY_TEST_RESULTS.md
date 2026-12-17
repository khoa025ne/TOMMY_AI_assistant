# TOMMY TEST RESULTS (RUN 50129225645)

- **Verified Code Commit SHA**: `dc674dcefac973517dc0396e839b5c4a4d89f1c2`
- **CI Run**: `50129225645` (`https://github.com/khoa025ne/TOMMY_AI_assistant/actions/runs/50129225645`)
- **Artifact**: `tommy-l2-evidence` (ID `17150358126`, SHA-256 `37c3baff7a250dba9fea1ef568b676dca7cd57aba695f59397cf201789d83bb9`)
- **AI API Spend**: **`0 VNĐ`** (`ai_calls_incurred = 0`)

## 1. Full Offline Repository Pytest Suite (`STEP 08`, `uv run pytest tests/ -q`)
- **Tổng kết**: **`364 passed, 0 failed, 0 skipped`** (`18.06s`, 1 Starlette deprecation warning).
- Bao gồm toàn bộ:
  - `tests/deployment/`: `test_docker_production_readiness.py`, `test_rc3_release_state.py` (8 tests), `test_rc3_restore_recovery.py` (8 tests) — toàn bộ patch ChatGPT Gate 1 + SSO + restore journal + concurrent WAL backup.
  - `tests/security/`: `test_boundaries.py`.
  - `tests/core/`: `test_budget.py`, `test_persistent_budget.py`, `test_grounding.py`, `test_integration_retention.py`, `test_local_cli.py`, `test_provider.py`, `test_storage.py`, `test_telemetry.py`, `test_turns.py`, `test_xah.py`, `test_xah_smoke.py` (100% `MockTransport`, `0 VNĐ`).
  - `tests/knowledge/`: `test_catalog.py`, `test_cli.py`, `test_index.py`, `test_retrieval.py` (conflict, restricted, supervisor, unknown, untrusted fixtures).
  - `tests/intelligence/`: `test_guide.py`, `test_planner.py`, `test_registry.py`.
  - `tests/tools/`: `test_actions_routing.py`, `test_capabilities.py`, `test_executor.py`.
  - `tests/setup/`: `test_baseline.py`, `test_schemas.py`, `test_scope.py`.
  - `tests/acceptance/`: `test_composition.py`, `test_gate.py`, `test_harness.py`, `test_http_body_limit.py`, `test_local_ops.py`, `test_read_only_intent.py`, `test_retrieval_provenance.py`, `test_scenarios.py`.
  - `tests/test_tommy_v2_knowledge_and_prompt.py`.

## 2. Shell Syntax & Real Linux Container QA (`L2-01` → `L2-12`)
- **`bash -n scripts/deploy/*.sh`**: `10/10` PASS.
- **`L2-01`–`L2-04`**: `Ubuntu / Linux 7.0.0-1020-azure`, `Docker 29.4.2`, `Compose v5.1.3`, `IMAGE_ID=sha256:e81ed7c9...`, `USER=10001:10001`, `L2-04_CONTAINER_IMAGE_MATCH=PASS`.
- **`L2-03` Security**: CycloneDX SBOM (`23,237 bytes`), Trivy CRITICAL (`ignore-unfixed=false`) **`0` CRITICAL** trên cả runtime & helper image, **`0` Python CVE**, **`0` secrets**.
- **`L2-05`–`L2-07`**: `UID=10001`, `RO_ROOTFS=PASS`, smoke `4/4` PASS, secret-file adapter PASS, `L2-06_LOG_SCAN=CLEAN`, persistence oracle `('qa-persist-conv-rc2', 'QA Persistence Probe RC2')` PASS qua stop/start & `--force-recreate`.
- **`L2-08` (8/8 PASS)**: `POSITIVE_RESTORE_ORACLE`, `NEG1_ACTIVE_VOLUME_BLOCKED`, `NEG2_TAMPERED_LAST_FILE_INVARIANCE`, `NEG3_UNSUPPORTED_FORMAT_VERSION`, `NEG4_MISSING_FILE`, `NEG5_WRONG_SCHEMA_AND_INVARIANCE` (`BACKUP_MS=428`, `RESTORE_MS=438`), **`NEG6_LEDGER_123_VND_NON_REGRESSION (preserved=123.0)`**, **`NEG7_INTERRUPTED_JOURNAL_RECOVERY`**.
- **`L2-09` (11/11 PASS trên `release_control.py`)**: `IMMUTABLE_DIGEST_GUARD`, `REAL_UPDATE_V1_TO_V2` (`4,649ms`), `EXPLICIT_ROLLBACK_V2_TO_V1` (`4,230ms`), `FORCED_FAILURE_AUTO_ROLLBACK` (`13,420ms`), `DEFAULT_ROLLBACK_AFTER_FORCED_FAILURE`, `POST_MIGRATION_FAILURE_GUARD (ROLLBACK_FAILED)`, `INTERRUPTED_RECOVERY_GUARD` (`rollback.sh --recover`), `FLOCK_CONTENTION`, `ACTIVE_STATE_DRIFT_GUARD`, `PENDING_UPDATE_BLOCK_GUARD`, `NO_KNOWN_GOOD_GUARD`.
- **`L2-10`–`L2-12`**: 200 requests `0` errors (`p50/p95/p99` < `2.3ms`), archive SHA-256 `0e90e3be...` reload khớp 100%, dynamic manifest sinh trực tiếp trong CI.

## 3. Frontend Integration (`FE_Drone_Web`, commit `aa62a6e`)
- `node --test tests/tommyNavigation.test.mjs`: **`11/11 PASS`** (toàn bộ 24 case Biên bản 17/12/2026).
- Production build: `DEV_LAB_CHUNKS=0`, không lộ API key, ẩn `TommyLiveAuthBar` ở mode web tích hợp.
