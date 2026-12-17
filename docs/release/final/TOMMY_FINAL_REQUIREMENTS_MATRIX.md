# TOMMY FINAL REQUIREMENTS MATRIX (MASTER_SPEC_V2)

- **Repository**: `https://github.com/khoa025ne/TOMMY_AI_assistant` (`tommy/07-integration`)
- **Verified Code Commit SHA**: `a5209f26912f175588b18336189cd55447739546`
- **GitHub Actions CI Run**: `50130474749` (`https://github.com/khoa025ne/TOMMY_AI_assistant/actions/runs/50130474749`)
- **Candidate Image ID**: `sha256:15922cb4da1cb10ad285a795ef12fd9102646434575448b1a66017efa24b5fb5` (`90,112,584 bytes`, Debian 13.8 Trixie, `USER 10001:10001`, `org.opencontainers.image.tommy.schema="0002_integration"`)
- **Archive SHA-256**: `689478aebf78ffe777848b63b056c39532ecf646c0d4a5d695e653b5434d9225` (`registry_digest: null`, `NOT_PUBLISHED`)
- **Artifacts**: `tommy-l2-evidence` (`17151359277`, SHA-256 `886aa6d47013bad2b171d7fa69dc103781a3e14a6f53604502e7eb4ac3a429d7`) · `tommy-api_ci-qa.cyclonedx.json` (`17151024719`, SHA-256 `e427df99fefa568d0fd6f499ba4e2802558baceb92925197a386b1ae9f6a805c`)
- **AI Model & QA Cost**: `pandaka/deepseek-v4.1-flash-1017` · **`0 VNĐ`** (`ai_calls_incurred = 0`)


| Req ID | Nhóm nghiệp vụ / Yêu cầu | Implementation | Test IDs / Evidence | Trạng thái | Phụ thuộc ngoài |
|---|---|---|---|---|---|
| **REQ-01** | SSO 1 lần (`POST /api/v1/tommy/session`) & Internal SSO Adapter | `src/tommy/app.py`, `live_be_client.py` | `test_readyz_blocks_on_pending_restore_journal_and_internal_sso_adapter`, `test_adversarial_sso_expiry_enforcement_and_malformed_inputs` | **BE_INTEGRATION_READY** | BE RoadGuard (`BLOCKED_BE_SSO`) |
| **REQ-02** | RBAC (`PM`/`SUP`), cô lập session & project | `src/tommy/tools/live_be_client.py`, `security/` | `tests/security/test_boundaries.py`, `test_adversarial_cross_session_cross_project_sqli_and_forged_tokens` | **PASS** | 32/125 GET chưa xác minh role (`BLOCKED_BE_RBAC`) |
| **REQ-03** | Bộ não Tommy (NLU, multi-goal, GUIDE vs ASSISTANT, evidence provenance) | `src/tommy/runtime.py`, `intelligence/` | `tests/intelligence/`, `tests/acceptance/`, `tests/core/test_grounding.py` | **PASS (Offline)** | Live BE data & E2E sau SSO |
| **REQ-04** | Quản lý dự án, nhân sự, media, drone, GIS, lỗi, sửa chữa, nghiệm thu, timeline, báo cáo | `src/tommy/tools/full_tool_catalog.json` (125 GET: 8 approved, 85 unverified, 32 fail-closed) | `tests/tools/`, `test_adversarial_ssrf_allowlist_and_32_empty_role_gets_fail_closed` | **PARTIAL** | BE RBAC & `uploadedBy`/`sourceChannel` |
| **REQ-05** | Điều hướng giao diện (`FE_Drone_Web` commit `aa62a6e`) | `FE_Drone_Web/src/features/tommy/navigationEngine.ts` | `tests/tommyNavigation.test.mjs` (`11/11`, 24 case Biên bản), `DEV_LAB_CHUNKS=0` | **PASS (Unit/Build)** | Authenticated Browser E2E trên VPC |
| **REQ-06** | Knowledge System & chặn DEMO KB ở server | `src/tommy/knowledge/` | `tests/knowledge/`, `tests/test_tommy_v2_knowledge_and_prompt.py` | **PASS (Fixture)** | Bộ SOP chính thức Hoàng Hải (`BLOCKED_KNOWLEDGE`) |
| **REQ-07** | AI Budget Ledger & Quota (DeepSeek V4.1 Flash) | `src/tommy/core/model/xah.py`, `restore.sh` | `tests/core/test_budget.py`, `test_persistent_budget.py`, `test_xah_smoke.py`, `L2-08_NEG6` (`123 VNĐ`) | **PASS** | Không |
| **REQ-08** | Docker Production, Backup/Restore, Update/Rollback & Zero-CRITICAL Security | `Dockerfile`, `scripts/deploy/`, `src/tommy/storage_guard.py` | `367/367` pytest, `L2-01`..`L2-12`, Trivy `0` CRITICAL (`ignore-unfixed=false`) | **PASS (`L2_CI_PASS`)** | Leader duyệt registry & VPC (`VPC_NOT_DEPLOYED`) |
