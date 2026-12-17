# TOMMY RC3 — BIÊN BẢN BÀN GIAO TỔNG THỂ (FINAL HANDOVER)

## 1. Trạng thái nghiệm thu trung thực
- **Đề xuất phạm vi Docker**: **`DOCKER_READY` (RC3 Verified on Linux CI `ubuntu-latest`, chờ Anty kiểm định độc lập)**
- **Trạng thái Production tổng thể**: **CHƯA `FINAL_PRODUCTION_READY`** (giữ nguyên các nhãn `PENDING_ANTY_INDEPENDENT_L2_REVIEW`, `BLOCKED_BE_SSO`, `BLOCKED_KNOWLEDGE`, `VPC_NOT_DEPLOYED`).

## 2. Định danh Release Candidate & Bằng chứng
- **Repository**: `https://github.com/khoa025ne/TOMMY_AI_assistant` (Branch: `tommy/07-integration`)
- **Verified Commit SHA**: `26e28672634b5607e3ab445e46098f49811338f2`
- **GitHub Actions CI Run**: `50121708343` (`https://github.com/khoa025ne/TOMMY_AI_assistant/actions/runs/50121708343`)
- **Candidate Image ID**: `sha256:9b966242c5ccefe695c126e320804c974b0d915a8070820a3df9fdbd8a4b660a` (`90,109,263 bytes`, Debian 13.8 Trixie, `USER 10001:10001`)
- **Archive SHA-256**: `b1ce65f77233f61997519e930c021a670e21e3d11d3291d6bce648c9436a8694` (`registry_digest: null`, `NOT_PUBLISHED`)
- **CI Artifacts**:
  - `tommy-l2-evidence` — ID `17149280191` · `34,366 bytes` · SHA-256 `f3aec5d69d40d9c1db75fc2b9b9a4a3adbbba236d6f02dce986cee01a2e44791`
  - `tommy-api_ci-qa.cyclonedx.json` — ID `17147102706` · `23,228 bytes` · SHA-256 `287754cf3b255084e077b2dc815ecbe01020d19d46b3caee9b9edbe954702289`
- **Gate 1 & Gate 2 Automated Tests**: **`190/190` offline tests PASS** (`7.10s`) + **8/8 `L2-08` real-Docker backup/restore/123-VND-ledger/journal-recovery PASS** + **10/10 `L2-09` real-Docker update/rollback/post-migration-failure/drift/lock PASS** + **11/11 FE navigation PASS**.
- **Security Gate**: **`0` CRITICAL CVEs tổng (kể cả unfixed)** trên cả runtime image và helper image; **`0` Python CVE**; **`0` secret leak**.
- **AI Model & Chi phí**: `pandaka/deepseek-v4.1-flash-1017` · **`0 VNĐ`** chi phí phát sinh trong toàn bộ RC3 (`ai_calls_incurred = 0`).
- **WIP Preservation**: Toàn bộ WIP ngoài phạm vi Docker/SSO được bảo toàn 100%; không force push, không merge `main`, không publish registry, không bypass TLS, không đụng production.

## 3. Bộ 8 Hồ sơ Bàn giao RC3 (`docs/release/rc3/`)
1. `TOMMY_RC3_IMPLEMENTATION_REPORT.md` — Chi tiết kiến trúc, chuỗi commit và so sánh hiệu năng RC2 vs RC3.
2. `TOMMY_RC3_TEST_MATRIX.md` — Toàn bộ kết quả 17/17 offline/P0 tests, `L2-01` → `L2-12`, và FE navigation 11/11.
3. `TOMMY_RC3_SECURITY_REVIEW.md` — Đóng triệt để `CVE-2023-45853` & `CVE-2025-7458` trên Debian 13.8 Trixie (`0` CRITICAL tổng), SBOM & supply chain.
4. `TOMMY_RC3_RELEASE_MANIFEST.json` — Manifest sinh trực tiếp từ CI Run `50119796466` cho commit `9e0c6e9`.
5. `TOMMY_ROADGUARD_INTEGRATION_HANDOFF.md` — Hợp đồng server-to-server `POST /v1/internal/sso/sessions` & ticket P0 cho BE RoadGuard.
6. `TOMMY_PRODUCTION_RUNBOOK.md` — Quy trình cài đặt, nâng cấp, rollback, backup/restore & recovery trên Linux VPC.
7. `TOMMY_REMAINING_BLOCKERS.md` — Danh sách blocker ngoài phạm vi và người chịu trách nhiệm tiếp theo.
8. `TOMMY_FINAL_HANDOVER.md` — Biên bản bàn giao tổng thể (tài liệu này).

## 4. Các bước tiếp theo theo trách nhiệm
1. **Anty (Kiểm định độc lập)**: Kiểm tra độc lập Run `50119796466`, commit `9e0c6e9`, artifact `17146822218` và xác nhận `DOCKER_READY`.
2. **BE Lead RoadGuard**: Triển khai `POST /api/v1/tommy/session` gọi sang `POST /v1/internal/sso/sessions` của Tommy và chốt ma trận phân quyền cho 32 GET endpoint.
3. **Owner / BA Hoàng Hải**: Cung cấp bộ tài liệu SOP chính thức đã duyệt để build `knowledge.db` production.
4. **Leader vận hành VPC**: Sau khi Anty xác nhận `DOCKER_READY`, merge vào `main`, duyệt `production-release-approval` để promote đúng archive đã quét lên private registry và triển khai lên VPC theo `TOMMY_PRODUCTION_RUNBOOK.md`.
