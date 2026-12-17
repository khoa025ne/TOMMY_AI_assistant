# TOMMY RC3 — BÁO CÁO BẢO MẬT & SUPPLY CHAIN (SECURITY REVIEW)

- **Commit SHA**: `9e0c6e903b1d06b62a668d46dd4cc9292449533b`
- **CI Run ID**: `50119796466` · **Artifact**: `tommy-l2-evidence` (`17146822218`, SHA-256 `d2bbc3ce...`) · `tommy-api_ci-qa.cyclonedx.json` (`17146657280`, SHA-256 `e183ee6d...`)

## 1. Xử lý triệt để hai CRITICAL CVE từ RC2 (`CVE-2023-45853` & `CVE-2025-7458`)
Thay vì xin ngoại lệ bảo mật trên Debian 12 Bookworm, RC3 đã nâng cấp base image và backup/restore helper image lên bản phát hành chính thức **Debian 13 Trixie (`python:3.12-slim-trixie@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016`)**:

| CVE | Gói bị ảnh hưởng (RC2 Bookworm) | Trạng thái RC3 (Debian 13.8 Trixie) | Bằng chứng Trivy Run `50119796466` |
|---|---|---|---|
| **CVE-2023-45853** | `zlib1g` (`1:1.2.13.dfsg-1+deb12u1`) | **FIXED** trong Debian 13 Trixie (`1:1.3.dfsg+really1.3.1-1+deb13u1`) | Không còn xuất hiện (`CRITICAL: 0`) |
| **CVE-2025-7458** | `libsqlite3-0` (`3.40.1-2+deb12u2`) | **FIXED** trong Debian 13 Trixie (`3.46.1-7+deb13u2`) | Không còn xuất hiện (`CRITICAL: 0`) |

- **Kết quả Trivy CRITICAL Gate với `ignore-unfixed: false`** (cả runtime image `tommy-api:ci-qa` và helper image `python:3.12-slim-trixie@sha256:5b5fe805...`): **`0` CRITICAL (PASS — không cần ngoại lệ bảo mật nào)**.
- **Full Vulnerability Inventory (`l2-03-trivy-full-vuln-report.txt`)**: `Total: 49 (HIGH: 49, CRITICAL: 0)` trên OS layer Debian 13.8; **`0` lỗ hổng trên toàn bộ Python packages (`python-pkg: 0`)**.
- **Independent Secret Scan Gate (`scanners: secret`, ALL severities)**: **`0` secrets (PASS)**.

## 2. Supply Chain & Pinned Artifacts
- **Runtime & Helper Base**: `python:3.12-slim-trixie@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016` (xác minh trực tiếp từ Docker Hub Registry v2 API với TLS đầy đủ).
- **UV Builder**: `ghcr.io/astral-sh/uv:0.6.14@sha256:3362a526af7eca2fcd8604e6a07e873fb6e4286d8837cb753503558ce1213664`.
- **`uv.lock` SHA-256**: `c8d20625293efa2555045fa2bb2d4915e5c2e73410723c4335a1e7b2ea287e13` (cài đặt `--frozen --no-dev`).
- **7 GitHub Actions**: toàn bộ pin bằng full 40-char commit SHA.
- **SBOM CycloneDX**: `tommy-api_ci-qa.cyclonedx.json` (`23,226 bytes`, SHA-256 `e183ee6d...`).
- **Single-Artifact Promotion**: `publish-private-release` chỉ chạy trên `main` + `push_registry=true` + `environment: production-release-approval`, xác minh `sha256sum -c` archive trước `docker load`.

## 3. Kiểm soát Runtime, Secret, Egress & Public Repository
- **Container Hardening**: `USER 10001:10001`, `read_only: true`, `cap_drop: [ALL]`, `no-new-privileges:true`, chỉ bind loopback `127.0.0.1:18010`.
- **Secrets**: Đọc qua Linux secret file (`TOMMY_XAH_API_KEY_FILE`, `TOMMY_INTERNAL_SSO_SECRET_FILE`, `chmod 400`, `chown 10001:10001`), không nhúng vào image, ENV dump, log hay artifact.
- **Data & AI Safety**: `TOMMY_NLU_EGRESS_APPROVED=0`, `TOMMY_ALLOW_DEMO_KNOWLEDGE_IN_LIVE=0`, `TOMMY_ALLOW_STANDALONE_LOGIN=0` trong `server` profile; chặn truy cập `/v1/internal/*` từ reverse proxy công khai.
- **Public Repo Safety**: Không có `.env` thật, DB SQLite, WAL/SHM, API key, JWT, private key hay dữ liệu RoadGuard thật trong Git history và CI artifacts.
