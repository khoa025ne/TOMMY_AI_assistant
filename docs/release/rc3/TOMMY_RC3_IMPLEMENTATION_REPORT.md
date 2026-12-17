# TOMMY RC3 — BÁO CÁO TRIỂN KHAI (IMPLEMENTATION REPORT)

- **Repository**: `https://github.com/khoa025ne/TOMMY_AI_assistant` (`tommy/07-integration`)
- **Verified RC3 Commit SHA**: `9e0c6e903b1d06b62a668d46dd4cc9292449533b` (từ baseline RC2 `3b988e8c9df0223f1a3664b3e0e8555f69db5dbf`)
- **GitHub Actions CI Run**: `50119796466` (`https://github.com/khoa025ne/TOMMY_AI_assistant/actions/runs/50119796466`)
- **Artifacts**:
  - `tommy-l2-evidence` (ID `17146822218`, `33,800 bytes`, SHA-256 `d2bbc3cef274cf814fcb944e8800085f13980132c7538c00f5b63dc1ed1637c0`)
  - `tommy-api_ci-qa.cyclonedx.json` (ID `17146657280`, `23,226 bytes`, SHA-256 `e183ee6d35a2f29f1be0b2763354d5a777d93d1e688811beb79933a4d5a8fcea`)
- **Model & AI Cost**: `pandaka/deepseek-v4.1-flash-1017` · **`0 VNĐ`** phát sinh (`ai_calls_incurred = 0`).

## 1. Chuỗi Commit RC3 theo phạm vi
| Commit SHA | Phạm vi | Nội dung chính |
|---|---|---|
| `e720831` | Docker / Tests | Chuyển `backup.sh` sang SQLite Online Backup API (`file:<db>?mode=ro`), bổ sung regression test Case A/B và update V1→V2 + explicit rollback |
| `049e551` | CI QA | Sửa tên cột `conversation_id` trong oracle đối chiếu sentinel hậu update/rollback |
| `c63ff4d` | Backend / SSO | Thêm fail-closed `restore.journal.json` guard tại `/readyz` (`503 BLOCKED`) và internal SSO adapter (`POST /v1/internal/sso/sessions`, `/revoke`) |
| `0492e8b` | Docker / Security | Transactional journaled restore (`restore.journal.json`, `.restore_prev_<txid>`, `--recover`), AI Budget Ledger Non-Regression Guard, ENOSPC guard, state-machine update/rollback, nâng base/helper sang `python:3.12-slim-trixie@sha256:5b5fe805...` (`0` CRITICAL kể cả unfixed) |
| `0b1e5e0` | Tests | Kiểm chứng phạm vi project RBAC (`200`/`403`) và thu hồi phiên (`401`) qua `/v1/live/project` |
| `9e0c6e9` | Backend / SSO | Sửa `revoke_delegated_session` gọi đúng `ScopedContextCache.invalidate_session` |

## 2. Những cải tiến kiến trúc P0 đã hoàn thiện
1. **Transactional Journaled Restore (`scripts/deploy/restore.sh`)**:
   - Phase A hoàn toàn read-only: kiểm tra `format_version == 2`, `complete is True`, danh mục DB bắt buộc (`tommy.db`, `xah-live-budget.db`), unique filename chéo section, cấm symlink/hardlink, byte size, SHA-256, `PRAGMA integrity_check`, `alembic_version` đọc chặt từ `tommy.db`, **AI Budget Ledger Non-Regression Guard** (từ chối snapshot làm giảm số dòng hoặc tổng VNĐ trừ khi có `--allow-ledger-regression` + `--reconciliation-note`), và kiểm tra dung lượng đĩa trống (ENOSPC).
   - Phase B: copy sang `.restore_stage_<txid>` + `fsync` + re-verify SHA-256, sao lưu target cũ sang `.restore_prev_<txid>`, ghi `restore.journal.json` (`state: COMMITTING`), thực hiện swap với auto-rollback 100% khi có bất kỳ lỗi I/O nào ở giữa; hỗ trợ `--recover` phục hồi sau `SIGKILL`/mất điện.
2. **Online WAL Backup (`scripts/deploy/backup.sh`)**:
   - Loại bỏ copy tuần tự `.db`/`.db-wal`/`.db-shm`; mở nguồn ở chế độ `file:<db>?mode=ro` và gọi trực tiếp `scon.backup(dcon)` (SQLite C-level online backup API) bảo đảm nhất quán ACID khi có concurrent writer.
3. **Update / Rollback State Machine (`scripts/deploy/update.sh`, `scripts/deploy/rollback.sh`)**:
   - Fail-closed `flock`, không nuốt lỗi `docker compose ps` / `docker inspect`, chặn drift giữa `active-release.json` và container chạy thật, chặn `PENDING_UPDATE` chưa phục hồi, tách rõ `known_good_image` / `previous_successful_image` / `failed_candidate_image`, chặn auto-rollback mù khi schema đã thay đổi (`exit 3`, `BLOCKED_SCHEMA_MIGRATED`).
4. **Backend & Internal SSO Readiness (`src/tommy/app.py`, `src/tommy/tools/live_be_client.py`)**:
   - `/readyz` trả `503 BLOCKED` khi tồn tại `restore.journal.json` chưa phục hồi.
   - Hoàn thiện `POST /v1/internal/sso/sessions` và `/revoke` xác thực qua `X-Tommy-Internal-Secret` (`hmac.compare_digest` từ Linux secret file `TOMMY_INTERNAL_SSO_SECRET_FILE`), không lộ ra `/tommy-api/`.
5. **Zero-CRITICAL Security Upgrade (`Dockerfile`, `.github/workflows/tommy-docker-ci.yml`)**:
   - Nâng base & helper image sang Debian 13 Trixie (`python:3.12-slim-trixie@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016`), loại bỏ triệt để cả `CVE-2025-7458` và `CVE-2023-45853`.

## 3. So sánh hiệu năng RC2 (`3b988e8`) vs RC3 (`9e0c6e9`)
| Chỉ số | RC2 (`3b988e8`) | RC3 (`9e0c6e9`) |
|---|---|---|
| Base OS | Debian 12.15 (Bookworm) | **Debian 13.8 (Trixie)** |
| Trivy CRITICAL (tổng, gồm unfixed) | 2 unfixed CRITICAL | **`0` CRITICAL (PASS `ignore-unfixed=false`)** |
| Trivy HIGH (tổng) | 75 | **`49`** (-35%) |
| Cold / Cached Build | 20 s / 1 s | **`17 s` / `0 s`** |
| Image Size | 91,615,387 bytes | **`90,108,831 bytes`** (-1.5 MB) |
| `/healthz` p50 / p95 (100 req) | 1.22 ms / 1.30 ms | **`0.98 ms` / `1.48 ms`** |
| `/readyz` p50 / p95 (100 req) | 1.22 ms / 1.27 ms | **`1.00 ms` / `1.14 ms`** |
| Backup / Restore (4 DBs) | 382 ms / 357 ms | **`351 ms` / `347 ms`** |
| Update V1→V2 / Explicit RB / Auto-RB | 2,951 ms / N/A / 12,470 ms | **`3,196 ms` / `2,237 ms` / `12,760 ms`** |

## 4. Giới hạn còn tồn tại
- `PENDING_ANTY_INDEPENDENT_L2_REVIEW` · `BLOCKED_BE_SSO` · `BLOCKED_KNOWLEDGE` · `VPC_NOT_DEPLOYED`.
