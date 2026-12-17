# TOMMY FINAL SECURITY REPORT

- **Repository**: `https://github.com/khoa025ne/TOMMY_AI_assistant` (`tommy/07-integration`)
- **Verified Code Commit SHA**: `a5209f26912f175588b18336189cd55447739546`
- **GitHub Actions CI Run**: `50130474749` (`https://github.com/khoa025ne/TOMMY_AI_assistant/actions/runs/50130474749`)
- **Candidate Image ID**: `sha256:15922cb4da1cb10ad285a795ef12fd9102646434575448b1a66017efa24b5fb5` (`90,112,584 bytes`, Debian 13.8 Trixie, `USER 10001:10001`, `org.opencontainers.image.tommy.schema="0002_integration"`)
- **Archive SHA-256**: `689478aebf78ffe777848b63b056c39532ecf646c0d4a5d695e653b5434d9225` (`registry_digest: null`, `NOT_PUBLISHED`)
- **Artifacts**: `tommy-l2-evidence` (`17151359277`, SHA-256 `886aa6d47013bad2b171d7fa69dc103781a3e14a6f53604502e7eb4ac3a429d7`) · `tommy-api_ci-qa.cyclonedx.json` (`17151024719`, SHA-256 `e427df99fefa568d0fd6f499ba4e2802558baceb92925197a386b1ae9f6a805c`)
- **AI Model & QA Cost**: `pandaka/deepseek-v4.1-flash-1017` · **`0 VNĐ`** (`ai_calls_incurred = 0`)


## 1. Vulnerability, Secret & Supply Chain Gate (Run `50130474749`)
- **Base & Helper Image**: `python:3.12-slim-trixie@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016` (Debian 13.8 Trixie).
- **Trivy CRITICAL (`ignore-unfixed=false`)**: **`0` CRITICAL** trên cả runtime image và helper image (đóng hoàn toàn `CVE-2023-45853` & `CVE-2025-7458`, không cần ngoại lệ bảo mật).
- **Python packages**: **`0` CVE**. **Secret scan (`scanners=secret`, ALL severities)**: **`0` secrets**.
- **Pinned Supply Chain**: 7 GitHub Actions pin full 40-char SHA; `uv.lock` SHA-256 `c8d20625293efa2555045fa2bb2d4915e5c2e73410723c4335a1e7b2ea287e13`; single-artifact promotion kiểm `sha256sum -c` trước `docker load` và yêu cầu `environment: production-release-approval`.

## 2. Boundary & Runtime Hardening
- `USER 10001:10001`, `read_only: true`, `cap_drop: [ALL]`, `no-new-privileges:true`, bind loopback `127.0.0.1:18010`.
- `server_storage_guard` giữ `LOCK_SH`; `restore.sh` giữ `LOCK_EX` + `.tommy-restore-journal`; `/readyz` trả `503 BLOCKED` nếu còn journal chưa phục hồi.
- `TOMMY_NLU_EGRESS_APPROVED=0`, `TOMMY_ALLOW_DEMO_KNOWLEDGE_IN_LIVE=0`, `TOMMY_ALLOW_STANDALONE_LOGIN=0` ở `server` profile; internal SSO dùng `hmac.compare_digest` từ `TOMMY_INTERNAL_SSO_SECRET_FILE`, thực thi `expires_at` tại `get_session()`, chặn `403` tại `/tommy-api/v1/internal/*`.
