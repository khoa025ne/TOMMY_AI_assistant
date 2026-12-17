# TOMMY RC3 — MA TRẬN KIỂM THỬ (TEST MATRIX)

- **Commit SHA**: `9e0c6e903b1d06b62a668d46dd4cc9292449533b`
- **CI Run ID**: `50119796466` (`ubuntu-latest`, `Docker 29.4.2`, `Compose v5.1.3`)
- **Artifact Checksum**: `tommy-l2-evidence` SHA-256 `d2bbc3cef274cf814fcb944e8800085f13980132c7538c00f5b63dc1ed1637c0`
- **AI Cost**: `0 VNĐ`

## 1. Offline Unit, Boundary, Security, SSO & P0 Regression Suite (`STEP 08`: 17/17 PASS)
| Nhóm kiểm thử | Bài test thực tế | Kết quả |
|---|---|---|
| Config & Boundary | `test_server_profile_rejects_unsafe_configs`, `test_server_http_boundary_healthz_readyz_and_login_block` | **PASS** |
| Linux Secret Adapter | `test_secret_file_adapter_reads_key_safely` (missing/present/rotation, zero leak) | **PASS** |
| Static & Script Integrity | `test_dockerfile_dockerignore_and_compose_hardening`, `test_deploy_scripts_embedded_python_compiles_cleanly`, `bash -n` (10/10 scripts) | **PASS** |
| ChatGPT Case A & B | `test_restore_regression_case_a_partial_overwrite_blocked`, `test_restore_regression_case_b_unsupported_format_version_999_rejected` | **PASS** |
| Schema & Duplicate | `test_restore_regression_duplicate_cross_section_and_schema_mismatch` | **PASS** |
| RC3 P0 Restore & Ledger | `test_restore_rc3_p0_missing_complete_missing_required_enospc_midcommit_and_ledger_guard` (missing `complete`, missing `xah-live-budget.db`, ledger regression `0 < 26 VND`, ENOSPC, mid-commit I/O failure index 1 auto-rollback, interrupted `SIGKILL` recovery `--recover`) | **PASS** |
| Concurrent WAL Backup | `test_backup_online_api_concurrent_wal_writer_consistency` | **PASS** |
| Readiness & Internal SSO | `test_readyz_blocks_on_pending_restore_journal_and_internal_sso_adapter` (`503` on pending journal, `503` unconfigured, `401` bad secret, `403` `must_change_password`/bad role, `200` PM register + `200`/`403` project RBAC + `401` post-revoke) | **PASS** |
| Knowledge & Prompt Safety | `tests/test_tommy_v2_knowledge_and_prompt.py` (demo KB blocked in live, prompt injection & negative numeric grader) | **PASS** |

## 2. Real Linux Container Validation (`L2-01` → `L2-12`, Run `50119796466`)
| Gate | Nội dung kiểm chứng | Bằng chứng thực tế | Trạng thái |
|---|---|---|---|
| **L2-01** | Runner, Git SHA, Docker & Compose | `Linux 7.0.0-1020-azure x86_64`, `Docker 29.4.2`, `Compose v5.1.3` | **PASS** |
| **L2-02** | Cold/Cached build & image metadata | Cold `17s`, Cached `0s`, Size `90,108,831 bytes`, `USER=10001:10001`, `IMAGE_ID=sha256:144f3e7e...` | **PASS** |
| **L2-03** | SBOM + Trivy CRITICAL (`ignore-unfixed=false`) + Secret + Helper | CycloneDX `23,226 bytes`, **`0` CRITICAL tổng** (runtime & helper), **`0` secrets**, `0` Python CVE | **PASS** |
| **L2-04** | Isolated Compose QA (`tommy-ci-qa`, port `18110`) | `L2-04_CONTAINER_IMAGE_MATCH=PASS` | **PASS** |
| **L2-05** | Non-root, RO rootfs, smoke, 3× startup | `UID=10001`, `RO_ROOTFS=PASS`, smoke `4/4` PASS; 3× startup `1432.73 / 1233.29 / 1230.33 ms` | **PASS** |
| **L2-06** | Linux secret-file adapter & log scan | `present=secret_file_ready`, `missing=secret_file_missing`, `L2-06_LOG_SCAN=CLEAN` | **PASS** |
| **L2-07** | Persistence oracle (stop/start + `--force-recreate`) | Exact readback `('qa-persist-conv-rc2', 'QA Persistence Probe RC2')` | **PASS** |
| **L2-08** | Online WAL backup + Journaled restore + 5 negative invariance tests | `BACKUP_MS=351`, `RESTORE_MS=347`, 4 DBs `integrity=ok`, `NEG1`–`NEG5` PASS, sentinel SHA-256 bất biến | **PASS** |
| **L2-09** | 8 real Docker update/rollback/lock/drift/recovery scenarios | `IMMUTABLE_DIGEST_GUARD`, `REAL_UPDATE_V1_TO_V2` (`3196ms`), `EXPLICIT_ROLLBACK_V2_TO_V1` (`2237ms`), `FORCED_FAILURE_AUTO_ROLLBACK` (`12760ms`), `FLOCK_CONTENTION`, `ACTIVE_STATE_DRIFT_GUARD`, `INTERRUPTED_RECOVERY_GUARD`, `NO_KNOWN_GOOD_GUARD` — **8/8 PASS** (kèm verify sentinel + schema + ledger 0 VNĐ sau mỗi bước) | **PASS** |
| **L2-10** | Resource stats & 200-req latency | Idle `0.16% CPU / 71.48 MiB`; Load `19.78% CPU / 72.06 MiB`; `/healthz` p50 `0.98ms` p95 `1.48ms`; `/readyz` p50 `1.00ms` p95 `1.14ms` (`0` errors) | **PASS** |
| **L2-11** | `docker save/load` archive SHA-256 identity | `41e40702a3c44578ccbf904497d7626724a7925cefbb36af81a1a72fc6942fd3`, reload `ImageID` khớp 100% | **PASS** |
| **L2-12** | Dynamic RC3 release manifest | Sinh `release-manifest.json` & `l2-verified-manifest-9e0c6e9.json` (`1.2.0-rc.3`, `NOT_PUBLISHED`) | **PASS** |

## 3. Frontend Integration (`FE_Drone_Web`, commit `aa62a6e`)
- `node --test tests/tommyNavigation.test.mjs`: **11/11 PASS** (gồm toàn bộ 24 case Biên bản 17/12/2026).
- Production bundle: `DEV_LAB_CHUNKS=0`, không nhúng API key, ẩn hoàn toàn `TommyLiveAuthBar` ở mode web tích hợp.

## 4. Hạng mục chưa thể test live (BLOCKED ngoài phạm vi)
- End-to-end RoadGuard WebSession → `POST /api/v1/tommy/session` → Live GET RBAC (`BLOCKED_BE_SSO`).
- Truy xuất SOP Hoàng Hải chính thức (`BLOCKED_KNOWLEDGE`).
- Authenticated Browser E2E trên VPC thật (`VPC_NOT_DEPLOYED`).
