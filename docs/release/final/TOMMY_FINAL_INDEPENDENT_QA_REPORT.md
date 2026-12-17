# TOMMY FINAL INDEPENDENT QA REPORT

- **Repository**: `https://github.com/khoa025ne/TOMMY_AI_assistant` (`tommy/07-integration`)
- **Verified Code Commit SHA**: `a5209f26912f175588b18336189cd55447739546`
- **GitHub Actions CI Run**: `50130474749` (`https://github.com/khoa025ne/TOMMY_AI_assistant/actions/runs/50130474749`)
- **Candidate Image ID**: `sha256:15922cb4da1cb10ad285a795ef12fd9102646434575448b1a66017efa24b5fb5` (`90,112,584 bytes`, Debian 13.8 Trixie, `USER 10001:10001`, `org.opencontainers.image.tommy.schema="0002_integration"`)
- **Archive SHA-256**: `689478aebf78ffe777848b63b056c39532ecf646c0d4a5d695e653b5434d9225` (`registry_digest: null`, `NOT_PUBLISHED`)
- **Artifacts**: `tommy-l2-evidence` (`17151359277`, SHA-256 `886aa6d47013bad2b171d7fa69dc103781a3e14a6f53604502e7eb4ac3a429d7`) · `tommy-api_ci-qa.cyclonedx.json` (`17151024719`, SHA-256 `e427df99fefa568d0fd6f499ba4e2802558baceb92925197a386b1ae9f6a805c`)
- **AI Model & QA Cost**: `pandaka/deepseek-v4.1-flash-1017` · **`0 VNĐ`** (`ai_calls_incurred = 0`)


## 1. Xác minh độc lập chuỗi chứng cứ
- Commit `a5209f26912f175588b18336189cd55447739546` tồn tại trên nhánh `tommy/07-integration`; CI Run `50130474749` chạy trực tiếp trên đúng SHA này; image build & scan (`sha256:15922cb4da1cb10ad285a795ef12fd9102646434575448b1a66017efa24b5fb5`) khớp 100% với archive reload (`689478aebf78ffe777848b63b056c39532ecf646c0d4a5d695e653b5434d9225`).
- Toàn bộ **`367 passed, 0 failed, 0 skipped`** (`12.93s`, `0 VNĐ` AI spend) gồm 3 test đối kháng mới trong `tests/deployment/test_independent_adversarial_qa.py`, 16 test Gate 1 của ChatGPT (`test_rc3_release_state.py`, `test_rc3_restore_recovery.py`), và toàn bộ test backend/security/knowledge/acceptance.

## 2. Kết quả kiểm thử đối kháng & độ bền dữ liệu (Run `50130474749`)
- **Adversarial Security**: Expired SSO session `401` + eviction, malformed `ttl_seconds` `400`, control-char `actor_id` `400`, cross-session/cross-project `403`, SQLi & path traversal `400`, forged Bearer `401`, SSRF metadata/file/evil host blocked, 32 empty-role GET fail-closed — **ALL PASS**.
- **Data & Budget Integrity (`L2-08` 8/8 PASS)**: Online SQLite backup (`289ms`) + durable undo journal restore (`293ms`), `NEG6_LEDGER_123_VND_NON_REGRESSION=PASS (preserved=123.0)`, `NEG7_INTERRUPTED_JOURNAL_RECOVERY=PASS`, concurrent WAL writer test PASS.
- **Release Controller (`L2-09` 11/11 PASS)**: `REAL_UPDATE_V1_TO_V2` (`3,267ms`), `EXPLICIT_ROLLBACK_V2_TO_V1` (`3,047ms`), `FORCED_FAILURE_AUTO_ROLLBACK` (`11,855ms`), `DEFAULT_ROLLBACK_AFTER_FORCED_FAILURE`, `POST_MIGRATION_FAILURE_GUARD (ROLLBACK_FAILED)`, `INTERRUPTED_RECOVERY_GUARD`, `FLOCK_CONTENTION`, `ACTIVE_STATE_DRIFT_GUARD`, `PENDING_UPDATE_BLOCK_GUARD`, `NO_KNOWN_GOOD_GUARD`.
