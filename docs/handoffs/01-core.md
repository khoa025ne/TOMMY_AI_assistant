# Bàn giao Lane 01 Core

- **Branch** `tommy/01-core`
- **Baseline** `21b40ea8ddb31e03354a65d56a703b59a8702789` (`tommy-local-baseline-v1`)
- **Trạng thái** `PARTIAL`. Gate local xanh, commit local bị chặn bởi quyền ghi Git của worktree.

Engine xử lý điều hướng semantic khớp nguyên câu với 0 model call, GUIDE có nguồn CURRENT với 1 call ở ca hợp lệ, và truy vấn đọc có evidence ID với tối đa 3 attempts kể cả retry hoặc repair. SSE và POST dùng chung claim, validation và accounting. Hủy và đổi revision chặn kết quả muộn. Demo hiển thị nhãn rõ ràng. Provider mặc định unavailable, còn adapter đã cấu hình vẫn yêu cầu HTTPX `MockTransport` trong lane này.

## Composition cho 07

| Thành phần | Import và constructor |
|---|---|
| Turn engine | `from tommy.core.orchestrator.engine import CoreOrchestrator`. `CoreOrchestrator(context=ContextPort, intelligence=IntelligencePort, retrieval=RetrievalPort, model=ModelPort, tools=ToolPort, navigation=NavigationPort, capabilities=CapabilityPort, conversations=ConversationStore, usage=UsageStore, limits=BudgetLimits, ledger=BudgetLedger, prices=PriceTable, guide=GuidePort, guide_progress=scope_to_guide_store, guide_versions={course_id: version})`. Các tham số từ `usage` trở đi là tùy chọn. `run` và `stream` theo frozen port. Route hủy gọi `await engine.cancel(actor, turn_id)`. |
| Provider | `from tommy.core.model.provider import ProviderAdapter, ProviderConfig, DemoModelAdapter`. `ProviderAdapter()` tắt mặc định. Mock tường minh dùng `ProviderAdapter(config, transport=mock_transport, resolve_credential=resolver)`. `ProviderConfig(base_url=..., model=..., credential_ref=..., timeout_ms=..., capabilities=frozenset(...), approved=False)`. `DemoModelAdapter()` chỉ ghép cho DEMO, cần corpus fixture chứa đúng đoạn trả lời nếu dùng chế độ trích dẫn. |
| Budget | `from tommy.core.budget.ledger import BudgetLedger, Price, PriceTable, TurnBudget`. Dùng chung một `BudgetLedger(now=..., accounting_tz=...)` cho các turns trong worker, mặc định UTC+07 để cắt ngày/tháng. Truyền `PriceTable((Price(version, effective_at, "VND", per_request=...),))` hoặc cặp `input_per_token` / `output_per_token`. Số tiền dùng `Decimal` và làm tròn bảo lưu lên 0,0001 VND. |
| SQLite | `from tommy.core.storage.repositories import create_sqlite_engine, SQLiteSessionStore, SQLiteConversationStore, SQLiteGuideProgressStore, SQLiteUsageStore, prune_storage`. Dùng `create_sqlite_engine(path)`, ba store session/conversation/usage nhận `engine`, guide nhận `(engine, scope)`. Các store hỗ trợ `clock=` để test. `await sessions.issue(actor, ttl=...)` trả bearer ngẫu nhiên, và `await conversations.switch_scope(actor, scope, project_id=..., entity=...)` tăng revision. |
| Migration và Lab | `migrations/core/0001_core.py`, revision `0001_core`, branch label `core`, root `down_revision=None`. 07 ghép vào cây Alembic tổng hợp và lên lịch `await prune_storage(engine)`. `SQLiteUsageStore.read(actor, scope, turn_id)` đọc usage từng turn. `read_trace(actor, trace_id)` yêu cầu developer trong cùng owner/session/revision. |

`ModelPort` phải giữ một model reservation trước attempt. `ModelResult.usage` là kết quả riêng của attempt. Core tính usage cuối từ các reservation và outcomes đã chấp nhận. Tool chỉ nhận ticket cho call cụ thể. Mức giá tham chiếu và hợp đồng upstream chưa xác minh. Thời điểm chốt giá lấy từ đồng hồ ledger, các lần trước giữ estimate và version ban đầu.

## Phạm vi và quyết định triển khai

- `model/provider.py` gửi request qua transport mock, giới hạn body, tách JSON và function calling, từ chối SSE. `budget/ledger.py` giữ quota và đếm attempt. Quota tiền được chia sẻ trong một process và reset khi process khởi động lại. Usage SQLite giữ số liệu từng turn, không khôi phục quota đã bảo lưu.
- `orchestrator/engine.py` và `grounding.py` kiểm nguồn và action trước khi trả. Câu trả lời kiến thức offline yêu cầu một đoạn nguyên văn từ nguồn đã cấp. Với nhiều tool, JSON synthesis chỉ được sắp thứ tự fact IDs đã xác minh. Engine chỉ dispatch tập đọc `RoadGuardRead`. Route/draft và hoàn thành guide cần composition hoặc hợp đồng evidence của 07.
- Kho lưu lịch sử tối thiểu. Câu hỏi gốc được thay bằng thông báo tĩnh. Dedup giữ fingerprint trong thời hạn chủ động. Retention mặc định 30 ngày cho lịch sử và 7 ngày cho telemetry, đồng thời xóa nội dung phiên hết hạn. Tombstone tối thiểu giữ định danh và quyền sở hữu để session, conversation hoặc turn đã hết hạn không thể sống lại.
- `telemetry/trace.py` chỉ tạo metadata theo danh sách cho phép, thời lượng monotonic và trace ID nội bộ. Trace stage lưu counts. Tokens, estimate và reported billing thuộc usage từng turn. Giá hoặc usage chưa biết giữ `null`. Xem [đề nghị hợp đồng](01-core-change-request.md) cho aggregate nhiều turn và xác minh membership chi tiết hơn.
- Đã đọc Skill Khoa tại `F:/Fake_admin/Downloads/mobile/FE_Drone_Mobile/.agents/skills/khoa-roadguard-mobile/SKILL.md`. Không có version khai báo. Bản mô tả Mineral Flow 02, SHA-256 `f1f6f1dbb95deef2ab1c0dbf0b49ba8583462b832a3657f1fd7366b0db5d8ce6`. Tham chiếu Setup, không dùng trong prompt runtime.

## Kiểm thử local

Dùng Python 3.12.10 và uv 0.9.18 tại `F:/FE_web/RoadGuard_Tommy_AI/.tools/bin/uv.exe`. Các lệnh `uv run` sử dụng `--locked --offline`. Dùng cache `.cache/01-uv` trong worktree, `--basetemp` trỏ vào thư mục riêng theo lượt dưới `.cache` và `-p no:cacheprovider` cho pytest do cache mặc định bị giới hạn quyền. Git cần `safe.directory` riêng từng process cho worktree này.

| Lệnh | Kết quả |
|---|---|
| `pytest tests/core -q -p no:cacheprovider --basetemp <temp>` | Exit 0, 70 pass, 0 fail/skip. Có kiểm Alembic up/down/up, race SQLite, scope A→B, POST/SSE dùng chung claim và cancellation accounting. |
| `pytest tests/setup -q -p no:cacheprovider --basetemp <temp>` | Exit 0, 23 pass, 0 fail/skip. Một deprecation warning từ Starlette TestClient. |
| `ruff check --no-cache src tests scripts migrations` | Exit 0. |
| `mypy --cache-dir .cache/01-final-mypy` | Exit 0, 26 file. |
| `python scripts/export_contracts.py --check` | Exit 0, 19 JSON Schema, OpenAPI và registry đồng bộ. |
| `python scripts/check_scope.py 01-core` | Exit 0, 16 đường dẫn trong lane. |
| `pytest tests/core/test_turns.py::test_benchmark_zero_call_turn -q -s -p no:cacheprovider` | Exit 0, fixture 1 lượt cold và 100 warm tuần tự, 0 model attempt. Cold 1,015 ms, warm p50 0,260 ms, p95 0,409 ms. Đo overhead local với ports bộ nhớ. Model wait và chất lượng model thật là NOT_RUN. |

Các cụm provider, budget, SQLite, turn và telemetry có RED rồi GREEN trên test mục tiêu. Review độc lập đã đối chiếu với baseline, kiểm race claim SQLite, hủy, quyền capability và phạm vi trước khi phát. Đã xử lý cleanup claim muộn, chốt accounting khi hủy, xác minh lại sau ghi telemetry và kiểm quyền ngay trước retrieval. Bằng chứng membership cho từng bản ghi từ tool là giới hạn hợp đồng đã ghi CR.

## Kiểm tra Git

`git add -- <16 đường dẫn chủ đích>` exit 128 vì sandbox từ chối tạo `F:/FE_web/RoadGuard_Tommy_AI/.git/worktrees/01-core/index.lock`. Mọi file triển khai được giữ trong worktree. HEAD vẫn ở baseline. Scope checker đọc cả file untracked. Khi metadata Git ghi được, stage đúng 16 đường dẫn trong `git status --short --untracked-files=all`, chạy `git diff --cached --check tommy-local-baseline-v1`, rồi tạo commit local.
