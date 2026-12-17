# TOMMY REMAINING BLOCKERS & HANDOFF OWNERSHIP (PHASE I)

- **Verified Code Commit SHA**: `dc674dcefac973517dc0396e839b5c4a4d89f1c2`
- **CI Run**: `50129225645` (`364/364` pytest PASS, `L2-01`..`L2-12` PASS, `0` CRITICAL CVE kể cả unfixed, `0 VNĐ` AI spend)
- **Artifact Checksums**:
  - `tommy-l2-evidence` (`17150358126`): `sha256:37c3baff7a250dba9fea1ef568b676dca7cd57aba695f59397cf201789d83bb9`
  - `tommy-api_ci-qa.cyclonedx.json` (`17151148069`): `sha256:006af2205d79093df9e28ab634a6755671a9781fc80fe4cf8fff4757bcc8955b`

## Danh sách Blocker ngoài phạm vi quyền hiện có (không tự vượt quyền)
| Mã Blocker | Nội dung phụ thuộc | Chủ sở hữu | Điều kiện gỡ & Cách kích hoạt |
|---|---|---|---|
| **PENDING_ANTY_INDEPENDENT_L2_REVIEW** | Kiểm định độc lập (Prompt 2 / Anty) đối chiếu commit `dc674dc`, Run `50129225645` và artifact checksums trước khi xác nhận `DOCKER_READY`. | **Prompt 2 / Anty** | Xác minh độc lập toàn bộ `L2-01`..`L2-12` & `364/364` tests. |
| **BLOCKED_BE_SSO** | RoadGuard BE chưa triển khai `POST /api/v1/tommy/session` gọi sang `POST /v1/internal/sso/sessions` & `/revoke` của Tommy. | **BE Lead RoadGuard** | Triển khai theo `TOMMY_BE_INTEGRATION_CONTRACT.md`, cấp chung secret `TOMMY_INTERNAL_SSO_SECRET_FILE`, chạy E2E login/scope/logout. |
| **BLOCKED_BE_RBAC** | 32/125 GET endpoint (gồm `members`, `survey-tasks`, `datasets`) chưa có ma trận phân quyền chính thức từ BE; trường `uploadedBy`/`sourceChannel`/cursor pagination chưa xác nhận. | **BE Lead + Owner** | Phê duyệt ma trận quyền & cập nhật `full_tool_catalog.json` có kiểm thử live. |
| **BLOCKED_KNOWLEDGE** | Chưa có bộ tài liệu SOP chính thức đã duyệt của Hoàng Hải (DEMO KB bị chặn cứng ở `server` profile). | **Owner / BA Hoàng Hải** | Cung cấp bộ SOP theo `TOMMY_KNOWLEDGE_ONBOARDING_GUIDE.md` để build `knowledge.db`. |
| **VPC_NOT_DEPLOYED** | Chưa merge `main`, chưa duyệt `production-release-approval` để promote image lên private registry, chưa deploy lên VPC và chưa chạy Authenticated Browser E2E thật. | **Leader vận hành VPC** | Sau khi Anty xác nhận `DOCKER_READY`, Leader merge `main`, bật `push_registry=true`, triển khai theo `docs/release/rc3/TOMMY_PRODUCTION_RUNBOOK.md`. |
