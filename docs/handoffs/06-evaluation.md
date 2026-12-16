# Bàn giao 06-evaluation

Nhánh `tommy/06-evaluation`. Base và HEAD `21b40ea8ddb31e03354a65d56a703b59a8702789`. Trạng thái bàn giao `PARTIAL` vì chưa có commit. Bộ đánh giá đã qua kiểm chứng local. Sandbox từ chối tạo `F:/FE_web/RoadGuard_Tommy_AI/.git/worktrees/06-evaluation/index.lock` khi stage 26 path chủ đích (`git add` exit 128). Nội dung được giữ trong worktree, chưa stage. Sau khi commit, lấy branch tip bằng `git rev-parse HEAD` để 07 review.

## Giao phẩm

- `evaluations/schema.json`, `fixtures.json`, `cases/` và [ma trận](../../evaluations/coverage.md) có 100 ca offline. GUIDE 12, ASSISTANT 20, RAG 15, TOOLS/UI 12, SECURITY 23, RESILIENCE 16, performance 1 và accessibility 1. Hai ca RAG holdout nằm trong file riêng. Có 3 ca live model và 3 ca live integration, đều `NOT_RUN`.
- `src/tommy/evaluation/` có loader, đánh giá typed và nguồn, adapter TurnOrchestrator/HTTP, guard socket/DNS, report đã lọc và đo benchmark. `scripts/evaluation/` có CLI chạy, gate và benchmark độc lập. `tests/acceptance/` và `tests/security/` kiểm harness, ma trận và ranh giới. [Threat model](../../evaluations/threat-model.md) và [phương pháp đo](../../evaluations/quality-gates.md) ghi các gate.
- [CR HTTP](06-evaluation-change-request.md) ghi sai lệch Setup trả 422 chung trong khi blueprint yêu cầu 400 cho JSON hỏng và 422 cho JSON đúng format nhưng sai schema. Ca golden giữ yêu cầu blueprint. Hợp đồng đóng băng dùng nguyên phiên bản 1.0.0.

## Interface cho 07

1. Trong fixture composition do 07 sở hữu, dựng app thật trên ASGI hoặc literal loopback, tạo DB temp và dựng phiên PM/SUP từ `Suite.fixtures`. `HttpTurnRunner(client, token, signals, probes, actor)` dùng bearer local, `trust_env=False` và không theo redirect. `PortTurnRunner(orchestrator, signals, probes)` gọi cổng đóng băng. Route theo từng actor/fixture nếu một lượt chạy có nhiều phiên. Probe history/cancel/Lab/SSE/click/UI và concurrency gọi cổng public phù hợp.
2. Ghi `Observation.exchanges` theo thứ tự lượt. Mỗi `Exchange` giữ body wire thực và HTTP status nếu có. Với `Signals`, lấy actor/scope đã xác minh, intent từ planner, tool/model/paid counters và số trace events từ lớp quan sát độc lập. `Signals.evidence_sources` ánh xạ evidence ID tới tuple source IDs quan sát được. Map các check từ port spy, store, UI, transport hoặc log đã lọc, kể cả thứ tự authorize trước I/O. `Observation.log_messages` chỉ dùng trong tiến trình để phát hiện marker. Kết quả hay counters mặc định từ `TurnResponse.usage` không thay thế quan sát tại cổng.
3. Gọi `run_suite(suite, revision, LocalComposition(health, runner))`, trong đó `health` hỏi app thật và phải trả `integration`. Sau đó `write_report` và `require_assembled_contract` để kiểm bằng chứng trong pytest 07. Adapter, probes và tín hiệu cần lấy từ fixture đã review của 07. Một callback health tự báo stage không xác thực nguồn bằng chứng. Test double của 06 chỉ được chấm `harness_only`. Thiếu probe/tín hiệu bắt buộc cho ca offline là `BLOCKED`. Gate đối chiếu revision và fingerprint diff tracked. Để cung cấp fingerprint khi có file mới, stage đúng file chủ đích trước khi chạy gate hoặc dùng commit đã tạo.
4. Chạy đủ 100 ca, không dùng skip cho ca offline. Các ca cần UI/click, revalidation sau revoke/đổi revision, trace/log, replay/cancel/concurrency và RAG đã ghép còn cần fixture 07. Chặn Critical/High, missing result, cross-scope, action sai, egress hoặc paid call. Provider và BE/routing live chờ lane 08.

## Tái chạy

Dùng uv 0.9.18, Python 3.12, cache và venv riêng của lane. Trong sandbox Windows của phiên, Git cần cấu hình `safe.directory` theo process với path dùng dấu `/`. Đặt `UV_NO_CACHE=1` và `--basetemp` mới dưới `.venv` mỗi lần để tránh cache/temp của tài khoản khác. Không đổi cấu hình toàn máy.

```powershell
uv run --locked --offline pytest -q -p no:cacheprovider --basetemp .venv/eval-check
uv run --locked --offline ruff check --no-cache .
uv run --locked --offline mypy
uv run --locked --offline python scripts/export_contracts.py --check
uv run --locked --offline python scripts/check_scope.py 06-evaluation
uv run --locked --offline python scripts/evaluation/run.py run --offline --output .venv/eval-report
uv run --locked --offline python scripts/evaluation/gate.py .venv/eval-report/report.json
uv run --locked --offline python scripts/evaluation/benchmark.py --samples 100 --output .venv/eval-report/benchmark.json
```

## Bằng chứng và giới hạn

- Hai lần RED thu collection exit 2 do thiếu module evaluator và report/gate. Fresh full pytest exit 0 gồm 54 pass, 0 fail, 0 skip và một cảnh báo deprecation TestClient của Setup. Kiểm âm tính bắt thiếu chứng cứ, citation sai locator, sai role, stale revision, HTTP 200 mang error, action dư, marker rò rỉ, model attempts dư, và guard bắt cả egress bị app nuốt exception.
- Ruff, mypy (26 file Python), schema export (19 schema, OpenAPI và registry), scope checker (26 path) và kiểm whitespace đều exit 0. UI baseline chạy `npm --prefix ui run test` (1 pass), `typecheck`, `build -- --outDir ../.venv/eval-ui-build`, exit 0. ACCESSIBILITY ở Studio ghép vẫn chờ 07.
- CLI offline exit 1, báo JSON/JUnit/text ghi 0 PASS, 0 FAIL, 100 BLOCKED, 6 NOT_RUN. Gate exit 1 vì thiếu composition, CLI live exit 2. Báo cáo mẫu dưới `.venv/eval-lane06-proof`. Lane 06 xác nhận harness và Setup, chưa nghiệm thu hành vi hệ thống ghép.
- Benchmark fixture validation exit 0, Windows AMD64 Intel 8 logical CPUs, Python 3.12.10, RAG corpus 0. Cold n=1 p50/p95 0,622/0,622 ms. Warm n=100 concurrency 1 p50/p95 0,061/0,073 ms và concurrency 4 là 0,166/0,235 ms. Số này chỉ đo xác thực request/response tổng hợp. RAG recall@k, citation precision trên corpus đã ghép, latency service, chi phí provider và mục tiêu model ≥95% chưa đo.
- Một subagent làm dữ liệu, một subagent audit/review chỉ đọc. Review phát hiện và đã sửa budget gate, revision/HTTP oracle và giới hạn từng lượt. Bản Skill Khoa đọc local ở `F:/Fake_admin/Downloads/mobile/FE_Drone_Mobile/.agents/skills/khoa-roadguard-mobile/SKILL.md`, Mineral Flow 02 ngày 13/12, không khai báo version, SHA-256 `f1f6f1dbb95deef2ab1c0dbf0b49ba8583462b832a3657f1fd7366b0db5d8ce6`. Skill không được dùng làm bằng chứng nghiệp vụ.

**Handoff BA** xác nhận hiện có bộ golden synthetic, các cổng chấm và gate offline. Nghiệm thu sản phẩm cần kết quả 07 trên service thật local. Sáu ca live cùng mục tiêu model giữ `NOT_RUN`.
