# TOMMY SECURITY ASSESSMENT (RUN 50129225645)

- **Commit SHA**: `dc674dcefac973517dc0396e839b5c4a4d89f1c2` · **CI Run**: `50129225645`
- **SBOM Artifact**: `tommy-api_ci-qa.cyclonedx.json` (ID `17151148069`, `23,237 bytes`, SHA-256 `006af2205d79093df9e28ab634a6755671a9781fc80fe4cf8fff4757bcc8955b`)

## 1. Kết quả Vulnerability & Secret Scanning (Fail-Closed)
- **Base & Helper Image**: `python:3.12-slim-trixie@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016` (Debian 13.8 Trixie).
- **Trivy CRITICAL Gate (`ignore-unfixed: false`, `exit-code: 1`)**:
  - Runtime image `tommy-api:ci-qa`: **`0` CRITICAL** (đóng triệt để cả `CVE-2023-45853` & `CVE-2025-7458`, không cần ngoại lệ bảo mật).
  - Backup/Restore helper image: **`0` CRITICAL**.
- **Full Vulnerability Inventory (`l2-03-trivy-full-vuln-report.txt`)**: `Total: 49 (HIGH: 49, CRITICAL: 0)` trên OS layer Debian 13.8; **`0` CVE trên toàn bộ Python packages (`python-pkg: 0`)**.
- **Independent Secret Scan (`scanners: secret`, ALL severities, `exit-code: 1`)**: **`0` secrets**.

## 2. Container, Storage, Auth & AI Safety Controls
- **Runtime Isolation**: `USER 10001:10001`, `read_only: true`, `cap_drop: [ALL]`, `no-new-privileges:true`, chỉ bind `127.0.0.1:18010`.
- **Storage Interlock**: `server_storage_guard` giữ `LOCK_SH` suốt vòng đời server; `restore.sh` giữ `LOCK_EX` + `.tommy-restore-journal` + exact logical `iterdump()` bảo vệ `xah-live-budget.db`, `model-budget.db`, `actor-quota.db`.
- **Auth & Internal SSO Boundary**: Standalone password login bị chặn `403` ở `server` profile; `/v1/internal/sso/sessions` dùng `hmac.compare_digest` từ Linux secret file `TOMMY_INTERNAL_SSO_SECRET_FILE` và bị chặn `403` tại reverse proxy công khai `/tommy-api/v1/internal/*`.
- **AI Egress & Prompt Injection**: `TOMMY_NLU_EGRESS_APPROVED=0`, `TOMMY_ALLOW_DEMO_KNOWLEDGE_IN_LIVE=0`, 32 empty-role GET endpoints giữ fail-closed, chặn untrusted instruction & tool hallucination (xác minh bởi `tests/security/`, `tests/knowledge/`, `tests/test_tommy_v2_knowledge_and_prompt.py`).
- **Supply Chain**: 7 GitHub Actions pin full 40-char SHA; `uv.lock` SHA-256 `c8d20625293efa2555045fa2bb2d4915e5c2e73410723c4335a1e7b2ea287e13`; `publish-private-release` chỉ chạy trên `main` + `push_registry=true` + `environment: production-release-approval` và kiểm `sha256sum -c` trước `docker load`.
