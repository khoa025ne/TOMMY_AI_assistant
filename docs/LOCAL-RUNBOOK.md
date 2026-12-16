# Vận hành Tommy cục bộ

Chạy PowerShell tại `F:\FE_web\TOMMY_CODEX_WORKTREES\07-integration`. Service dùng Python đã có và bind `127.0.0.1:8010`. DEMO mặc định tắt. Khi bật DEMO, chỉ cấp phiên PM hoặc SUP trên `demo-project` với dữ liệu tổng hợp.

```powershell
$py = 'F:/FE_web/RoadGuard_Tommy_AI/.venv/Scripts/python.exe'
$env:PYTHONPATH = "$PWD/src"
$env:PYTHONUTF8 = '1'
$env:TOMMY_STORAGE_DIR = "$PWD/storage"
$env:TOMMY_LOCAL_DEMO = '1'
& $py -B -m tommy init
& $py -B -m tommy doctor
& $py -B -m tommy run
```

Trong PowerShell thứ hai, đặt lại `$py`, `PYTHONPATH` và đúng `TOMMY_STORAGE_DIR`. Chạy `& $py -B -m tommy health`, `& $py -B -m tommy status` hoặc `& $py -B -m tommy stop`. `run` và `health` nhận `--port` khi cần cổng riêng. `stop` đặt tín hiệu của instance theo thư mục dữ liệu. Sau khi tiến trình thoát sạch, dùng lại `run` để khởi động. Với marker còn lại sau khi crash, kiểm tra tiến trình thuộc đúng instance trước khi người vận hành dọn marker `server.instance`.

## Gọi API DEMO

```powershell
$api = 'http://127.0.0.1:8010'
$session = Invoke-RestMethod "$api/v1/demo/session" -Method Post -ContentType 'application/json' -Headers @{ Origin = $api } -Body '{"preset":"pm"}'
$auth = @{ Authorization = "Bearer $($session.session_token)" }
$turn = @{
  conversation_id = 'demo-run'
  client_turn_id = '01'
  mode = 'assistant'
  message = 'mở tiến độ'
  context = @{ project_id = 'demo-project'; revision = 0 }
} | ConvertTo-Json -Depth 4 -Compress
Invoke-RestMethod "$api/v1/turns" -Method Post -ContentType 'application/json; charset=utf-8' -Headers $auth -Body ([Text.Encoding]::UTF8.GetBytes($turn))
Invoke-RestMethod "$api/v1/conversations/demo-run" -Headers $auth
Invoke-RestMethod "$api/v1/session/revoke" -Method Post -Headers $auth
Remove-Variable session, auth
```

Dùng client ID mới cho lượt mới. Gửi cùng payload đến `POST /v1/turns/stream` để nhận SSE `start`, `final`, `done` và các sự kiện trạng thái khi có. Cùng ID và cùng payload dùng kết quả đã lưu. Cùng ID với payload khác trả 409. Hủy sớm bằng `POST /v1/turns/cancel-by-client` với scope hiện tại và `client_turn_id`. Khi biết ID server, dùng `POST /v1/turns/{turn_id}/cancel`. Để thử GUIDE, dùng mode `guide`, câu “Hướng dẫn vận hành dự án” và ID lượt/hội thoại mới. Gửi scope, course, version và step được cấp đến `POST /v1/guide/check` để server đọc lại chứng cứ của bước. Mỗi `POST /v1/actions/resolve` cần `confirmed: true` và action ID do server cấp. Route chỉ trả kết quả phân giải hoặc nội dung nháp để người dùng xem.

`GET /healthz` báo giai đoạn lắp ghép. `GET /v1/capabilities` trả trạng thái theo phiên. `TOMMY_LOCAL_DEVELOPER=1` giới hạn Lab cho phiên DEMO trong tiến trình được cấu hình. Usage, trace và knowledge có đọc cục bộ theo quyền. Báo cáo acceptance lấy từ CLI. Xem schema và các route còn lại tại [OpenAPI 1.1.0](../contracts/http.openapi.json).

## SQLite và sao lưu

| Đường dẫn mặc định trong worktree 07 | Dữ liệu |
|---|---|
| `storage/tommy.db` | Phiên, hội thoại, lượt, admission, receipts, usage và trace. Alembic `0001_core → 0002_integration`, WAL và khóa ngoại. |
| `storage/knowledge-demo.db` | FTS5 DEMO ghim digest, tạo khi bật DEMO. |
| `storage/knowledge.db` | Catalog owner duyệt, tạo khi publish. Runtime chỉ phục vụ corpus DEMO theo phiên. CLI dùng đường dẫn này cho catalog owner. |
| `storage/model-budget.db` | Tổng reserve bằng Decimal theo user/ngày, user/tháng và toàn service/tháng, tạo khi có giá đã biết. Runtime DEMO giữ model vô hiệu hóa. |
| `%LOCALAPPDATA%\TommyAI\storage\xah-smoke.db` | Ledger độc lập của smoke XAH, trần lũy kế 200 VND. Giữ nguyên ledger này qua restart và restore service. |

Mỗi worktree và lượt kiểm thử chọn thư mục riêng. SQLite, sidecars và snapshot nằm trong thư mục bỏ qua bởi Git. Lịch sử giữ tối đa 30 ngày, telemetry 7 ngày. Prompt gốc không được giữ trong lịch sử. Maintenance chạy lúc startup và mỗi giờ, revoke khóa quyền ngay và purge dọn theo vòng đời.

Giới hạn mặc định theo lượt là 3 model attempts, 8 tool calls, 2 vòng tool, 24.000 byte, 1.200 token đầu ra và 20 giây. Các biến `TOMMY_BUDGET_MAX_VND`, `TOMMY_BUDGET_USER_DAILY_VND`, `TOMMY_BUDGET_USER_MONTHLY_VND` và `TOMMY_BUDGET_TOTAL_MONTHLY_VND` nhận số Decimal VND. Provider service vẫn tắt khi đặt các biến này.

```powershell
& $py -B -m tommy backup "$PWD/.cache/snapshot-01"
& $py -B -m tommy restore "$PWD/.cache/snapshot-01" "$PWD/.cache/restored-01"
$env:TOMMY_STORAGE_DIR = "$PWD/.cache/restored-01"
& $py -B -m tommy doctor
```

Dùng tên đích mới dưới thư mục cha có sẵn. Snapshot kiểm SHA-256, SQLite integrity và foreign keys. Snapshot hiện gồm Core và các DB knowledge hiện diện. Restore vô hiệu mọi bearer grant trong DB đích để phiên đã thu hồi không sống lại từ snapshot cũ. Người vận hành mở phiên DEMO mới sau restore và lịch sử thuộc phiên cũ đi qua vòng đời purge. Ledger model và XAH có vòng đời riêng. Việc mở model có phí trong service cần chính sách phục hồi quota trước khi dùng với restore. Kiểm migration up/down/up trên DB tổng hợp bằng `tests/core/test_local_cli.py::test_migration_up_down_up`. Downgrade schema xóa bảng hoặc cột tích hợp, nên chỉ kiểm trên bản thử hoặc snapshot đã xác minh.

## Duyệt nguồn và chuẩn bị smoke XAH

49 mục research-only đang nằm ngoài corpus runtime. Bốn nguồn DEMO là synthetic. Dùng workflow audit, digest, confirm, ingest, retire và rollback trong [hướng dẫn duyệt nguồn](../knowledge/source-approval.md).

```powershell
& $py -B -m tommy.core.model.xah_smoke --dry-run
```

Lệnh trên trả `terms_unverified` và `attempts: 0`. Sau khi xác minh giá trần mỗi lượt, hiệu lực, retention và khả năng text nonstream của đúng model, operator chạy dry run có chứng cứ để nhận mã một lần. Dùng biến do operator điền với mã tham chiếu đã xác minh, giá trần và hạn ISO 8601.

```powershell
& $py -B -m tommy.core.model.xah_smoke --dry-run --attest-verified-terms --max-call-vnd $maxCallVnd --price-ref $priceRef --retention-ref $retentionRef --capability-ref $capabilityRef --valid-until $validUntil
```

Sau khi có đồng ý chi riêng, operator có thể đặt khóa mới bằng script `setup-secrets.ps1` do người dùng quản lý. Nhập vào prompt ẩn của script để ghi DPAPI theo tài khoản Windows hiện tại tại `%LOCALAPPDATA%\TommyAI\secrets\xah-api-key.dpapi`. Nếu dùng nhập ẩn cho một lượt, thêm `-ReadMaskedKey` vào wrapper dưới đây và dán khóa tại prompt PowerShell. Giữ khóa khỏi tham số lệnh, lịch sử và chat. Xoay khóa từng lộ trước khi thử.

```powershell
.\scripts\Invoke-XahSmoke.ps1 -PythonExe $py -ConsentXah -AttestVerifiedTerms -DryRunId $dryRunId -MaxCallVnd $maxCallVnd -PriceRef $priceRef -RetentionRef $retentionRef -CapabilityRef $capabilityRef -ValidUntil $validUntil
```

Wrapper truyền khóa qua môi trường tiến trình con và giải phóng buffer cục bộ. Smoke dùng một câu tổng hợp tiếng Việt, tối đa một attempt với reservation đã lưu. Giá dự toán và giá provider báo có trường riêng. Giá báo thiếu giữ `null`.
