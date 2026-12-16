# AI Core và Storage Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Use superpowers:subagent-driven-development only when explicitly authorized. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Xây turn engine offline có authorization, idempotency, budget và telemetry.

**Architecture:** Tách budget, model, repositories và orchestration trong core. Chỉ ghép với cổng đóng băng và fake theo từng test.

**Tech Stack:** Python 3.12, Pydantic, HTTPX mock, SQLAlchemy, SQLite, Alembic, pytest.

**Spec:** `TOMMY_CODEX_PROMPT_PACK/01-AI-CORE.md` trong ZIP, [blueprint](../blueprint/product.md), [contracts](../blueprint/contracts.md).

## Global Constraints

- Python 3.12, Node 24 LTS, dependency lock chung. Tuân theo AGENTS và vùng ghi trong ownership.
- PM/SUP Web, hai mode `guide` và `assistant`; không ghi nghiệp vụ. Scope verified trước IO.
- Các phase local chỉ dùng fixture rõ nhãn. Không provider/BE/routing thật, Docker, push, deploy hoặc sửa repo chính.
- UTC trên wire, hiển thị `vi-VN` / `Asia/Ho_Chi_Minh`. Dữ liệu thiếu khác zero, source proposed không xác nhận live.
- Thực hiện trong worktree được cấp. Đọc source locator và kiểm baseline tag/branch/HEAD, không sửa setup/shared trong lane 01–06.

### Task 1 — Provider an toàn

**Files:** `src/tommy/core/model/provider.py`. Test `tests/core/test_provider.py`.

**Interfaces consumed:** `ModelPort.complete(request: ModelRequest, budget: RequestBudget) -> ModelResult (async)`.

**Produces:** ProviderAdapter.complete; dùng transport inject và kiểm configured trước tạo request.

- [ ] Viết từng kiểm thử sau, lấy inputs synthetic và role/scope từ fixture trong lane.
  - **CORE-06 · test_disabled.** Disabled trả typed unavailable. Mock riêng cho JSON/tool mode, auth/rate-limit/5xx/timeout, malformed, unknown tool và capability stream. Fixture gắn DEMO. Cố định assertion `assert result.finish == FinishReason.UNAVAILABLE and outbound_attempts == 0`.
- [ ] RED: chạy `uv run --locked --offline pytest tests/core/test_provider.py -q`. Kiểm test fail do hành vi còn thiếu, giữ lõi assertion và ghi lỗi cụ thể.
- [ ] GREEN: hiện thực trách nhiệm trên tại các file đã chỉ định. Giữ signature import từ shared contracts; dùng fake/mocks ở boundary để kiểm đúng ca. Chạy lại `uv run --locked --offline pytest tests/core/test_provider.py -q`.
- [ ] Refactor sau khi xanh. Kiểm scope `uv run --locked --offline python scripts/check_scope.py 01-core`, review delta của task, stage file cụ thể và commit local.

### Task 2 — Budget và usage

**Files:** `src/tommy/core/budget/ledger.py`. Test `tests/core/test_budget.py`.

**Interfaces consumed:** `RequestBudget.reserve_model(estimated_vnd: Vnd | None) -> BudgetDecision; reserve_tool(call_id: Identifier) -> BudgetDecision; reserve_round() -> BudgetDecision; usage() -> Usage (async)`.

**Produces:** TurnBudget hiện thực RequestBudget với reserve atomic và ledger Decimal.

- [ ] Viết từng kiểm thử sau, lấy inputs synthetic và role/scope từ fixture trong lane.
  - **CORE-05 · test_reservation_and_cancel.** Kiểm bốn reservation cạnh tranh, retry/fallback/repair đếm chung, dedup cùng client_turn_id, hủy không phát attempt mới. Cố định assertion `assert [entry.allowed for entry in decisions] == [True, True, True, False]`.
  - **CORE-07 · test_unknown_billing.** Giá versioned theo request/token, kiểm giới hạn ngày/tháng, unknown reserve nếu có hạn mức tiền, Decimal khi đổi giá. Cố định assertion `assert usage.input_tokens is None and usage.reported_vnd is None`.
- [ ] RED: chạy `uv run --locked --offline pytest tests/core/test_budget.py -q`. Kiểm test fail do hành vi còn thiếu, giữ lõi assertion và ghi lỗi cụ thể.
- [ ] GREEN: hiện thực trách nhiệm trên tại các file đã chỉ định. Giữ signature import từ shared contracts; dùng fake/mocks ở boundary để kiểm đúng ca. Chạy lại `uv run --locked --offline pytest tests/core/test_budget.py -q`.
- [ ] Refactor sau khi xanh. Kiểm scope `uv run --locked --offline python scripts/check_scope.py 01-core`, review delta của task, stage file cụ thể và commit local.

### Task 3 — Lưu trữ và scope

**Files:** `src/tommy/core/storage/repositories.py`, `migrations/core/0001_core.py`. Test `tests/core/test_storage.py`.

**Interfaces consumed:** `ConversationStore.claim(context: VerifiedContext, request: TurnRequest) -> TurnClaim; finalize(context: VerifiedContext, request: TurnRequest, response: TurnResponse) -> bool (async)`.

**Produces:** SQLiteConversationStore, SQLiteSessionStore, SQLiteGuideProgressStore và SQLiteUsageStore triển khai protocols.

- [ ] Viết từng kiểm thử sau, lấy inputs synthetic và role/scope từ fixture trong lane.
  - **CORE-08 · test_session_scope.** Kiểm owner/session/project khi read; switch A→B tăng revision, bỏ action/scope cũ. Cố định assertion `assert other_actor_detail is None and revoked_actor is None`.
  - **CORE-09 · test_sqlite_race.** Dùng temp SQLite WAL, race dedup, compare fingerprint, migrations up/down, guide source/version và retention. Cố định assertion `assert sum(claim.status == ClaimStatus.NEW for claim in claims) == 1`.
- [ ] RED: chạy `uv run --locked --offline pytest tests/core/test_storage.py -q`. Kiểm test fail do hành vi còn thiếu, giữ lõi assertion và ghi lỗi cụ thể.
- [ ] GREEN: hiện thực trách nhiệm trên tại các file đã chỉ định. Giữ signature import từ shared contracts; dùng fake/mocks ở boundary để kiểm đúng ca. Chạy lại `uv run --locked --offline pytest tests/core/test_storage.py -q`.
- [ ] Refactor sau khi xanh. Kiểm scope `uv run --locked --offline python scripts/check_scope.py 01-core`, review delta của task, stage file cụ thể và commit local.

### Task 4 — Orchestration có căn cứ

**Files:** `src/tommy/core/orchestrator/engine.py`. Test `tests/core/test_turns.py`.

**Interfaces consumed:** `TurnOrchestrator.run(request: TurnRequest, actor: ActorContext) -> TurnResponse (async); stream(request: TurnRequest, actor: ActorContext) -> AsyncIterator[StreamEvent]`.

**Produces:** CoreOrchestrator inject ContextPort, IntelligencePort, RetrievalPort, ModelPort, ToolPort, NavigationPort và stores.

- [ ] Viết từng kiểm thử sau, lấy inputs synthetic và role/scope từ fixture trong lane.
  - **CORE-01 · test_exact_action.** Fast path khi intent chính xác và scope/capability hợp lệ. Cố định assertion `assert navigate.usage.model_attempts == 0 and not negated.actions`.
  - **CORE-02 · test_grounded_guide.** Chỉ retrieve sau authorize, abstain khi thiếu nguồn. Cố định assertion `assert grounded.usage.model_attempts == 1 and not no_evidence.actions`.
  - **CORE-03 · test_bounded_read.** Tool read authorized, work queue bounded; tính KPI bằng code. Cố định assertion `assert 1 <= response.usage.model_attempts <= 2 and response.facts[0].evidence_id`.
  - **CORE-04 · test_deny_before_io.** Kiểm unknown tool, stale/context ngoài project, instruction trong data chỉ là dữ liệu. Cố định assertion `assert denied.error.code == ErrorCode.FORBIDDEN and outbound_attempts == 0`.
  - **CORE-10 · test_late_invalid_final.** Partial khi facts không đủ; idempotency cùng ID ở stream/POST; cancellation chặn final đến muộn. Cố định assertion `assert not invalid.actions and cancelled.status == TurnStatus.CANCELLED`.
- [ ] RED: chạy `uv run --locked --offline pytest tests/core/test_turns.py -q`. Kiểm test fail do hành vi còn thiếu, giữ lõi assertion và ghi lỗi cụ thể.
- [ ] GREEN: hiện thực trách nhiệm trên tại các file đã chỉ định. Giữ signature import từ shared contracts; dùng fake/mocks ở boundary để kiểm đúng ca. Chạy lại `uv run --locked --offline pytest tests/core/test_turns.py -q`.
- [ ] Refactor sau khi xanh. Kiểm scope `uv run --locked --offline python scripts/check_scope.py 01-core`, review delta của task, stage file cụ thể và commit local.

### Task 5 — Trace và benchmark fixture

**Files:** `src/tommy/core/telemetry/trace.py`. Test `tests/core/test_telemetry.py`.

**Interfaces consumed:** `UsageStore.record_trace(actor: ActorContext, scope: Scope, event: TraceEvent) -> None; read_trace(actor: ActorContext, trace_id: Identifier) -> TraceReport | None (async)`.

**Produces:** Stage trace helper tạo enum metadata và benchmark với fake.

- [ ] Viết từng kiểm thử sau, lấy inputs synthetic và role/scope từ fixture trong lane.
  - **CORE-11 · test_trace_redacted.** Trace public enum và IDs/counts an toàn, kiểm không đọc trace của actor khác. Cố định assertion `assert fixture_secret not in encoded_trace`.
  - **CORE-12 · test_benchmark_fixture.** Báo p50/p95 và sample, cold/warm, không gán latency model thật. Cố định assertion `assert report['sample_count'] > 0 and report['model'] == 'NOT_RUN'`.
- [ ] RED: chạy `uv run --locked --offline pytest tests/core/test_telemetry.py -q`. Kiểm test fail do hành vi còn thiếu, giữ lõi assertion và ghi lỗi cụ thể.
- [ ] GREEN: hiện thực trách nhiệm trên tại các file đã chỉ định. Giữ signature import từ shared contracts; dùng fake/mocks ở boundary để kiểm đúng ca. Chạy lại `uv run --locked --offline pytest tests/core/test_telemetry.py -q`.
- [ ] Refactor sau khi xanh. Kiểm scope `uv run --locked --offline python scripts/check_scope.py 01-core`, review delta của task, stage file cụ thể và commit local.

## Review và bàn giao

- [ ] Chạy `uv run --locked --offline pytest tests/core/test_provider.py tests/core/test_budget.py tests/core/test_storage.py tests/core/test_turns.py tests/core/test_telemetry.py -q`, lint và scope checker, lưu exit code và số test. Đối chiếu [coverage matrix](coverage.md) trước review.
- [ ] Kiểm source grounding, authorization trước side effects, typed failure, provenance và offline isolation. Handoff `docs/handoffs/01-core.md` ghi constructor/import, files, known gaps, CR, commit SHA và cách tái chạy.

## Checklist chi tiết triển khai

- [x] Budget `ledger.py`. RED/GREEN cho `TurnBudget`, `BudgetLedger`, `PriceTable` với reservation tranh chấp, hết hạn, mức ngày/tháng, tiền chưa biết, giá hiệu lực và đối soát attempt. Bọc `RequestBudget` cho từng model attempt hoặc tool call để kiểm trần và chống đếm kép.
- [x] Trace `trace.py`. RED/GREEN cho allowlist metadata, đồng hồ monotonic và p50/p95 trên turn fixture. Lưu usage qua `UsageStore` theo actor và scope.
- [x] Engine `engine.py` và bộ kiểm tra căn cứ. RED/GREEN cho verify/claim, exact navigation, guide có nguồn, tool read/schema/revision, repair, cancel và stream. Kiểm quyền lại ở ranh giới IO và trước finalize, không phát action do model sinh.
- [x] Provider và SQLite dùng file disjoint, review diff theo CORE-01–12 và chạy gate. [Bàn giao](../handoffs/01-core.md) có kết quả test, giới hạn và trạng thái Git.
- [ ] Commit local. Sandbox từ chối tạo `index.lock` cho Git metadata của linked worktree. Các thay đổi đã được giữ tại chỗ.
