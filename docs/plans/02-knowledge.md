# Knowledge và Hybrid RAG Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Use superpowers:subagent-driven-development only when explicitly authorized. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Lập chỉ mục SQLite local với provenance, scope, version và fallback keyword.

**Architecture:** Catalog kiểm hash/approval trước chunk/index. Retrieval filter trước scoring, bổ sung vector khi provider được cấu hình rõ.

**Tech Stack:** Python 3.12, SQLite FTS5, NumPy, PyYAML safe loader, pytest.

**Spec:** `TOMMY_CODEX_PROMPT_PACK/02-RAG-KNOWLEDGE.md` trong ZIP, [blueprint](../blueprint/product.md), [contracts](../blueprint/contracts.md).

## Global Constraints

- Python 3.12, Node 24 LTS, dependency lock chung. Tuân theo AGENTS và vùng ghi trong ownership.
- PM/SUP Web, hai mode `guide` và `assistant`; không ghi nghiệp vụ. Scope verified trước IO.
- Các phase local chỉ dùng fixture rõ nhãn. Không provider/BE/routing thật, Docker, push, deploy hoặc sửa repo chính.
- UTC trên wire, hiển thị `vi-VN` / `Asia/Ho_Chi_Minh`. Dữ liệu thiếu khác zero, source proposed không xác nhận live.
- Thực hiện trong worktree được cấp. Đọc source locator và kiểm baseline tag/branch/HEAD, không sửa setup/shared trong lane 01–06.

### Task 1 — Intake và chunk

**Files:** `src/tommy/knowledge/catalog.py`, `src/tommy/knowledge/chunking.py`, `knowledge/manifest.yaml`. Test `tests/knowledge/test_catalog.py`.

**Interfaces consumed:** `EvidenceChunk(source: SourceCitation, text: Text, score: FiniteNumber, ...)`.

**Produces:** Catalog và chunker dựng source_id/version/locator từ manifest đã duyệt.

- [ ] Viết từng kiểm thử sau, lấy inputs synthetic và role/scope từ fixture trong lane.
  - **RAG-01 · test_stable_chunks.** Hash giới hạn path, reject symlink/archive unsafe, giữ heading/row header và điều kiện; research_only không tự vào corpus runtime. Cố định assertion `assert first.chunk_id == second.chunk_id and first.source.locator == second.source.locator`.
- [ ] RED: chạy `uv run --locked --offline pytest tests/knowledge/test_catalog.py -q`. Kiểm test fail do hành vi còn thiếu, giữ lõi assertion và ghi lỗi cụ thể.
- [ ] GREEN: hiện thực trách nhiệm trên tại các file đã chỉ định. Giữ signature import từ shared contracts; dùng fake/mocks ở boundary để kiểm đúng ca. Chạy lại `uv run --locked --offline pytest tests/knowledge/test_catalog.py -q`.
- [ ] Refactor sau khi xanh. Kiểm scope `uv run --locked --offline python scripts/check_scope.py 02-knowledge`, review delta của task, stage file cụ thể và commit local.

### Task 2 — Index và rollback

**Files:** `src/tommy/knowledge/index.py`, `scripts/knowledge/cli.py`. Test `tests/knowledge/test_index.py`.

**Interfaces consumed:** `EmbeddingPort.embed(texts: Sequence[str]) -> EmbeddingBatch (async)`.

**Produces:** SQLiteKnowledgeIndex theo generation và CLI audit/ingest/rebuild/search/status.

- [ ] Viết từng kiểm thử sau, lấy inputs synthetic và role/scope từ fixture trong lane.
  - **RAG-02 · test_incremental.** Re-ingest idempotent, file retire/changed bỏ eligibility, cache hash/version. Cố định assertion `assert first.generation == unchanged.generation and first.generation != changed.generation`.
  - **RAG-07 · test_keyword_fallback.** Keyword thật khi embedding disabled; vectors finite, đúng dimensions/version, không semantic claim từ fixture. Cố định assertion `assert result and disabled_vectors == ()`.
  - **RAG-08 · test_rollback.** Gây lỗi ingest giữa transaction, verify index live giữ nguyên. Cố định assertion `assert current_generation == last_good_generation`.
  - **RAG-09 · test_zero_network.** Không auto fetch hay download model. Benchmark corpus 100/1000/10000 synthetic nếu phù hợp. Cố định assertion `assert network_attempts == 0`.
- [ ] RED: chạy `uv run --locked --offline pytest tests/knowledge/test_index.py -q`. Kiểm test fail do hành vi còn thiếu, giữ lõi assertion và ghi lỗi cụ thể.
- [ ] GREEN: hiện thực trách nhiệm trên tại các file đã chỉ định. Giữ signature import từ shared contracts; dùng fake/mocks ở boundary để kiểm đúng ca. Chạy lại `uv run --locked --offline pytest tests/knowledge/test_index.py -q`.
- [ ] Refactor sau khi xanh. Kiểm scope `uv run --locked --offline python scripts/check_scope.py 02-knowledge`, review delta của task, stage file cụ thể và commit local.

### Task 3 — Scoped retrieval

**Files:** `src/tommy/knowledge/retrieval.py`. Test `tests/knowledge/test_retrieval.py`.

**Interfaces consumed:** `RetrievalPort.retrieve(query: RetrievalQuery) -> list[EvidenceChunk] (async)`.

**Produces:** SQLiteRetriever consume VerifiedContext, có FTS5, rank fusion và budget evidence.

- [ ] Viết từng kiểm thử sau, lấy inputs synthetic và role/scope từ fixture trong lane.
  - **RAG-03 · test_vietnamese.** Accent-fold search phụ, exact enum ưu tiên, giữ văn bản gốc. Cố định assertion `assert hit_ids('do phu') == hit_ids('độ phủ')`.
  - **RAG-04 · test_role_scope.** Lọc trước scoring theo actor/role/project/version. Cố định assertion `assert not restricted_hit_ids`.
  - **RAG-05 · test_proposed_only_opt_in.** Tách query PROPOSED tường minh, không trộn CURRENT. Cố định assertion `assert all(chunk.source.applicability == Applicability.PROPOSED for chunk in proposed_hits)`.
  - **RAG-06 · test_conflict_abstain.** Trả chứng cứ xung đột có qualifiers để core công bố partial. Cố định assertion `assert not no_evidence and conflict_source_count == 2`.
  - **RAG-10 · test_untrusted_input.** Nguồn không có quyền policy, quoted text đánh dấu untrusted. Cố định assertion `assert injected.untrusted is True and restricted_marker not in public_text`.
- [ ] RED: chạy `uv run --locked --offline pytest tests/knowledge/test_retrieval.py -q`. Kiểm test fail do hành vi còn thiếu, giữ lõi assertion và ghi lỗi cụ thể.
- [ ] GREEN: hiện thực trách nhiệm trên tại các file đã chỉ định. Giữ signature import từ shared contracts; dùng fake/mocks ở boundary để kiểm đúng ca. Chạy lại `uv run --locked --offline pytest tests/knowledge/test_retrieval.py -q`.
- [ ] Refactor sau khi xanh. Kiểm scope `uv run --locked --offline python scripts/check_scope.py 02-knowledge`, review delta của task, stage file cụ thể và commit local.

## Review và bàn giao

- [ ] Chạy `uv run --locked --offline pytest tests/knowledge/test_catalog.py tests/knowledge/test_index.py tests/knowledge/test_retrieval.py -q`, lint và scope checker, lưu exit code và số test. Đối chiếu [coverage matrix](coverage.md) trước review.
- [ ] Kiểm source grounding, authorization trước side effects, typed failure, provenance và offline isolation. Handoff `docs/handoffs/02-knowledge.md` ghi constructor/import, files, known gaps, CR, commit SHA và cách tái chạy.

## Checklist thực thi tại worktree 02

- [x] Intake. `load_catalog(path, root, expected_sha256, demo=False)` ghim digest catalog từ bên duyệt. Catalog Setup chỉ hỗ trợ audit 49 mục research-only. `chunk_source(asset, target_chars)` giữ điều kiện, bảng, trạng thái và operation. Kiểm hash, traversal/symlink, giới hạn parser, định danh và trích dẫn.
- [x] Index. `SQLiteKnowledgeIndex(path).rebuild(catalog, ...)` tạo generation ổn định, chỉ cập nhật nguồn đổi, thu hồi nguồn bỏ, áp dụng trong một transaction. Kiểm cache, vector typed, rollback và network guard.
- [x] Retrieval. `SQLiteRetriever(index).retrieve(query)` triển khai frozen port. Lọc metadata trước khi nạp text/vector hoặc dùng FTS. Kiểm exact enum, tiếng Việt, typo có từ neo, opt-in, evidence budget và xung đột.
- [x] CLI và benchmark. `audit/ingest/rebuild/search/status` thao tác cục bộ, ghi DB cần opt-in. Đo fixture có đáp án độc lập và p50/p95 ở 100/1.000/10.000 chunks.
- [x] Audit/review chỉ đọc và fresh full gate Python. [Bằng chứng và tình trạng cập nhật nhánh](../handoffs/02-knowledge.md).
