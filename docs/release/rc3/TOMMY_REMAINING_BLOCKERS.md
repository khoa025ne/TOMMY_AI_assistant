# TOMMY RC3 — DANH SÁCH BLOCKER CÒN LẠI (REMAINING BLOCKERS)

- **Commit SHA**: `9e0c6e903b1d06b62a668d46dd4cc9292449533b` · **CI Run**: `50119796466`
- **Artifact Checksum**: `tommy-l2-evidence` SHA-256 `d2bbc3cef274cf814fcb944e8800085f13980132c7538c00f5b63dc1ed1637c0`

## 1. Blocker trong phạm vi Docker / Security
- **0 blocker kỹ thuật còn mở.** Tất cả P0 data integrity, AI budget ledger guard, transactional journaled restore, update/rollback state machine, và 2 CRITICAL CVE (`CVE-2023-45853`, `CVE-2025-7458`) đã được đóng hoàn toàn (`0` CRITICAL tổng kể cả unfixed trên Debian 13.8 Trixie).
- **Cổng kiểm định bắt buộc còn lại cho `DOCKER_READY`**:
  - `PENDING_ANTY_INDEPENDENT_L2_REVIEW` — **Chủ sở hữu**: Anty / Reviewer độc lập. Cần đối chiếu độc lập Run `50119796466`, commit `9e0c6e9`, và artifact `17146822218` + `17146657280`.

## 2. Blocker ngoài phạm vi Docker (chặn `FINAL_PRODUCTION_READY`)
| Mã Blocker | Mô tả chính xác | Phạm vi quyền | Người chịu trách nhiệm |
|---|---|---|---|
| **BLOCKED_BE_SSO** | RoadGuard BE chưa triển khai `POST /api/v1/tommy/session` để xác thực `WebSession` + `X-CSRF-TOKEN` và gọi `POST /v1/internal/sso/sessions` của Tommy. | Repo Backend RoadGuard (C#) | **BE Lead RoadGuard** |
| **BLOCKED_BE_RBAC** | 32 GET endpoint trong catalog chưa có ma trận phân quyền chính thức từ BE (bao gồm `members`, `survey-tasks`, `datasets`); giữ fail-closed. | Repo Backend RoadGuard / BA | **BE Lead + Owner** |
| **BLOCKED_KNOWLEDGE** | Chưa có bộ tài liệu SOP chính thức đã duyệt của Hoàng Hải để build `knowledge.db` production (demo KB bị khóa cứng ở `server` profile). | Tri thức nội bộ Hoàng Hải | **Owner / BA Hoàng Hải** |
| **VPC_NOT_DEPLOYED** | Chưa merge `main`, chưa bật `push_registry=true` qua `production-release-approval`, chưa deploy lên VPC thật và chưa chạy Authenticated Browser E2E trên môi trường tích hợp thật. | Hạ tầng VPC & Private Registry | **Leader vận hành VPC** |
| **LOCAL_WIN_DOCKER_TLS** | Máy Windows local có lỗi proxy/chứng chỉ TLS (`x509: certificate signed by unknown authority` tới `auth.docker.io`); đã xử lý sạch bằng Linux CI Runner `ubuntu-latest` mà không bypass TLS. | Máy trạm Windows cục bộ | **IT / Owner** (không chặn VPC Linux) |
