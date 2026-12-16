# Tích hợp Local và Final QA Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Use superpowers:subagent-driven-development only when explicitly authorized. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Ghép sáu lane đủ bằng chứng thành candidate offline và nghiệm thu toàn bộ.

**Architecture:** Integration worktree từ baseline; review diff/scope/CR rồi merge tuần tự và wire shared app. Native nếu hỗ trợ đúng root/ref/branch.

**Tech Stack:** FastAPI, SQLite/Alembic, React/Vite, pytest, Node/AJV.

**Spec:** `TOMMY_CODEX_PROMPT_PACK/07-INTEGRATION-FINAL-QA.md` trong ZIP, [blueprint](../blueprint/product.md), [contracts](../blueprint/contracts.md).

## Global Constraints

- Python 3.12, Node 24 LTS, dependency lock chung. Tuân theo AGENTS và vùng ghi trong ownership.
- PM/SUP Web, hai mode `guide` và `assistant`; không ghi nghiệp vụ. Scope verified trước IO.
- Các phase local chỉ dùng fixture rõ nhãn. Không provider/BE/routing thật, Docker, push, deploy hoặc sửa repo chính.
- UTC trên wire, hiển thị `vi-VN` / `Asia/Ho_Chi_Minh`. Dữ liệu thiếu khác zero, source proposed không xác nhận live.
- Thực hiện trong worktree được cấp. Đọc source locator và kiểm baseline tag/branch/HEAD, không sửa setup/shared trong lane 01–06.

### Task 1 — Gate và review sáu branch

**Files:** `docs/handoffs/07-integration.md`. Test `tests/setup/test_scope.py`.

**Interfaces consumed:** `scripts/check_scope.py <lane> --head <branch>`.

**Produces:** Review setup+handoff, merge-base, clean trạng thái, overlap, test evidence và loại lỗi Critical/High.

- [ ] Viết từng kiểm thử sau, lấy inputs synthetic và role/scope từ fixture trong lane.
  - **INTG-GATE · test_branches.** Đọc handoffs tại tip, review spec/quality, CR theo cùng commit version/schema. Dừng ghép thiếu lane bắt buộc. Cố định assertion `assert all(branch.ancestor and branch.scope_ok and branch.ready for branch in branches)`.
- [ ] RED: chạy `uv run --locked --offline pytest tests/setup/test_scope.py -q`. Kiểm test fail do hành vi còn thiếu, giữ lõi assertion và ghi lỗi cụ thể.
- [ ] GREEN: hiện thực trách nhiệm trên tại các file đã chỉ định. Giữ signature import từ shared contracts; dùng fake/mocks ở boundary để kiểm đúng ca. Chạy lại `uv run --locked --offline pytest tests/setup/test_scope.py -q`.
- [ ] Refactor sau khi xanh. Kiểm scope đối chiếu phạm vi và nguồn phê duyệt, review delta của task, stage file cụ thể và commit local.

### Task 2 — Composition và migration

**Files:** `src/tommy/app.py`, `src/tommy/config.py`, `migrations/env.py`. Test `tests/acceptance/test_composition.py`.

**Interfaces consumed:** `create_app(settings: Settings | None = None) -> FastAPI; TurnOrchestrator.run/stream; SessionStore.resolve/revoke; ConversationStore.claim/finalize/cancel`.

**Produces:** Wire tất cả cổng, aggregate revision chain, UI capability và chế độ disabled mặc định.

- [ ] Viết từng kiểm thử sau, lấy inputs synthetic và role/scope từ fixture trong lane.
  - **INTG-WIRE · test_assembled.** Fixture full GUIDE/ASSISTANT/Lab; actual integration auth/scope/dedup/SSE/cancel/SQLite existing compatibility. Cố định assertion `assert replay.turn_id == first.turn_id and unavailable_live_capabilities`.
- [ ] RED: chạy `uv run --locked --offline pytest tests/acceptance/test_composition.py -q`. Kiểm test fail do hành vi còn thiếu, giữ lõi assertion và ghi lỗi cụ thể.
- [ ] GREEN: hiện thực trách nhiệm trên tại các file đã chỉ định. Giữ signature import từ shared contracts; dùng fake/mocks ở boundary để kiểm đúng ca. Chạy lại `uv run --locked --offline pytest tests/acceptance/test_composition.py -q`.
- [ ] Refactor sau khi xanh. Kiểm scope đối chiếu phạm vi và nguồn phê duyệt, review delta của task, stage file cụ thể và commit local.

### Task 3 — Toàn bộ gate offline

**Files:** `docs/LOCAL-RUNBOOK.md`, `docs/BE-INTEGRATION-HANDOFF.md`, `docs/RELEASE-READINESS.md`. Test `tests/acceptance/test_release_gate.py`.

**Interfaces consumed:** `POST /v1/turns và /v1/turns/stream, GET /healthz, /v1/capabilities, /v1/lab/*`.

**Produces:** Runbook loopback, báo chi phí, coverage, benchmark cold/warm, visual evidence và rollback.

- [ ] Viết từng kiểm thử sau, lấy inputs synthetic và role/scope từ fixture trong lane.
  - **INTG-QA · test_release_gate.** Chạy pytest/ruff/mypy/schema, npm test/typecheck/build/E2E khả dụng và harness against assembled. Tag candidate local sau pass; giữ main/worktrees. Cố định assertion `assert critical_failures == 0 and paid_attempts == 0 and mandatory_checks_passed`.
- [ ] RED: chạy `uv run --locked --offline pytest tests/acceptance/test_release_gate.py -q`. Kiểm test fail do hành vi còn thiếu, giữ lõi assertion và ghi lỗi cụ thể.
- [ ] GREEN: hiện thực trách nhiệm trên tại các file đã chỉ định. Giữ signature import từ shared contracts; dùng fake/mocks ở boundary để kiểm đúng ca. Chạy lại `uv run --locked --offline pytest tests/acceptance/test_release_gate.py -q`.
- [ ] Refactor sau khi xanh. Kiểm scope đối chiếu phạm vi và nguồn phê duyệt, review delta của task, stage file cụ thể và commit local.

## Review và bàn giao

- [ ] Chạy test đầy đủ theo gate của prompt, lưu exit code và số test. Đối chiếu [coverage matrix](coverage.md) trước review.
- [ ] Kiểm source grounding, authorization trước side effects, typed failure, provenance và offline isolation. Handoff `docs/handoffs/07-integration.md` ghi constructor/import, files, known gaps, CR, commit SHA và cách tái chạy.
