# Bàn giao 07 integration

Trạng thái **LOCAL_PARTIAL**. API và CLI DEMO chạy độc lập trên loopback. Acceptance bắt buộc còn ca FAIL và BLOCKED. Remote Operator giữ quyền review, stage và commit.

| Mục | Giá trị |
|---|---|
| Worktree | `F:\FE_web\TOMMY_CODEX_WORKTREES\07-integration` |
| Nhánh | `tommy/07-integration` |
| Baseline | `21b40ea8ddb31e03354a65d56a703b59a8702789` |
| HEAD đã ghép sáu lane | `95858a90d9b1a4698f666d1e4198664bc5a69f6e` |
| Bản giao | Source và tài liệu trong worktree, commit chờ Remote Operator |

## Hành vi đã ghép

- `src/tommy/app.py`, `runtime.py`, `http_boundary.py` kết nối FastAPI, xác thực phiên DEMO PM/SUP, scope/revision, Core, planner, FTS5, tool đọc, navigation và SQLite. Có POST, SSE, lịch sử, replay, cancel sớm/muộn, revoke và Lab đọc theo quyền. Body có giới hạn cả khi nhận chunked.
- `migrations/core/0002_integration.py` và `src/tommy/core/storage/repositories.py` thêm admission bền vững và GUIDE receipt. Giao dịch SQLite tuần tự hóa admission với cancel, revoke và thay scope. Ca hai worker giữ adapter thứ hai tại ranh giới, cancel qua worker khác, sau đó xác nhận adapter thứ hai không chạy. SSE và replay trả trạng thái cancelled. Usage đếm các tool đã được cấp admission.
- `src/tommy/intelligence/guide.py` và `intelligence/demo/` chạy course synthetic có phiên bản. Endpoint kiểm tra chỉ nhận selector của bước. Readback server, binding về actor/session/project/entity, revision, predicate và course version quyết định tiến độ. Click, receipt giả và scope cũ đã được thử. Course DEMO PM kiểm hồ sơ dự án mẫu hiện diện. Course SUP đọc trạng thái gói được giao. Cả hai dùng `demo-v2`.
- `src/tommy/local_ops.py` cung cấp CLI init, status, doctor, run, health, stop và snapshot SQLite. Restore vô hiệu bearer grant để tránh hồi sinh phiên đã thu hồi. Lab kiểm cả cấu hình tiến trình hiện tại và quyền của phiên. Hai hồi quy từng trả 200 ngoài dự kiến trước khi sửa, sau sửa trả 401 và 403 tương ứng.
- `src/tommy/knowledge/` cung cấp owner approval/import/retire/rollback offline. Runtime gắn corpus DEMO riêng, bốn nguồn/bốn chunk. Danh mục đầy đủ có 20 Rules và 26 Skills đăng ký. Thực thi tùy bằng chứng và capability. [Duyệt nguồn](../../knowledge/source-approval.md)
- `src/tommy/core/model/xah.py`, `xah_smoke.py` và `scripts/Invoke-XahSmoke.ps1` dành cho smoke riêng sau khi owner xác minh điều khoản và đồng ý chi. Runtime service giữ provider disabled. Smoke offline dùng HTTPX MockTransport. Trong lượt này có 0 paid attempt, 0 VND và 0 lần gọi BE, routing hoặc embedding.

## Sáu change request

| CR | Kết quả trong 07 | Phần còn mở |
|---|---|---|
| 01 Core | Provenance model do server cấp. Citation gắn project/entity và evidence ID trỏ trực tiếp nguồn. Kiểm bản ghi trộn project. AggregateUsage tách trần 3 của từng lượt. Admission bền vững, quota reserve Decimal theo user/ngày/tháng. | Service trả usage reported/estimated riêng. Cơ chế settlement VND của service với giá thực và chính sách khôi phục quota cần xác minh trước khi bật. XAH smoke có ledger reserve/settle độc lập. |
| 02 Knowledge | Kết quả retrieval typed, allowlist từ plan thu hẹp trước chấm điểm. Conflict/unavailable làm abstain, source IDs được xác minh với catalog. | Corpus owner chưa duyệt. Fixture conflict tầng retrieval có test. Ca golden conflict qua bộ gốc còn FAIL. |
| 03 Intelligence | ID giữ ngoặc, schema 1.1.0. GUIDE dùng receipt server và bind scope/version. | Production workflow và evidence policy chờ owner duyệt. |
| 04 Tools | Semantic action được validate lúc phát và resolve. DEMO có typed read và draft/copy. Eligibility và routing fail closed. | Chờ binding project/package/item, PLAN/TASK, batch/package, delegated scope, policy và route provider. [Handoff BE](../BE-INTEGRATION-HANDOFF.md) |
| 05 UI | API có `/v1/guide/check` cho tiến độ/chứng cứ và `/v1/turns/cancel-by-client` cho hủy trước ID server. | Studio giữ file cũ, chưa kiểm consumer 1.1 hoặc render. |
| 06 Evaluation | HTTP malformed JSON 400, JSON sai schema 422, kiểm qua app thực và spy. Bộ gốc chạy trên DB tách riêng từng ca. | Fixture, mapping và probe còn sai lệch chi tiết trong readiness. Lab evaluation hiện trả 503. |

## Chuyển hợp đồng 1.0 sang 1.1

Regenerate với `scripts/export_contracts.py`. Thay đổi có schema Python, OpenAPI, registry, evaluation schema và registry contract version. Source ID chấp nhận ngoặc. Actor, action và project IDs giữ validator riêng. Consumer có kiểm version cứng cần nạp artifact 1.1. Usage mỗi lượt vẫn dùng trần cũ. Lab aggregate có schema riêng cho nhiều lượt. Receipt cũ thiếu binding và readback sẽ được kiểm lại trước khi ghi nhận progress. Giữ snapshot trước migration và chạy thử downgrade trên bản sao. [Runbook vận hành](../LOCAL-RUNBOOK.md)

## Kiểm tra và quyết định

Lệnh, exit code, kết quả từng ca, đánh giá tiêu chí và giới hạn benchmark nằm trong [release readiness](../RELEASE-READINESS.md). Operator có thể xác minh lại HEAD bằng lệnh đọc sau.

```powershell
git --no-optional-locks -c safe.directory=F:/FE_web/TOMMY_CODEX_WORKTREES/07-integration rev-parse HEAD
git --no-optional-locks -c safe.directory=F:/FE_web/TOMMY_CODEX_WORKTREES/07-integration status --short
git --no-optional-locks -c safe.directory=F:/FE_web/TOMMY_CODEX_WORKTREES/07-integration diff --check
```

**Bàn giao BA.** DEMO API/CLI đã có dữ liệu synthetic và hai mode theo PM/SUP. Hủy liên worker và hoàn thành GUIDE có bằng chứng đã có hồi quy. Để chốt acceptance còn cần khớp ngữ nghĩa và fixture gốc, bổ sung probe thực cho các ca BLOCKED, quyền/source live từ owner và commit đã review để gắn revision cho báo cáo. Các ca UI thuần render nằm ngoài phạm vi kỳ này. Sáu ca live giữ NOT_RUN.
