# Bàn giao Setup và Master Blueprint

Repo local `F:\FE_web\RoadGuard_Tommy_AI`, nhánh `main`. Contract `1.0.0` theo Prompt 00. Các quyết định và giới hạn tại [blueprint](../blueprint/decisions.md), [audit nguồn](../blueprint/source-audit.md) và [phân quyền file](../ownership.yaml). Tám [kế hoạch](../plans/coverage.md) bao phủ 64 mã nghiệm thu của 01–06 và các gate 07–08.

## Môi trường đã xác minh

Git `2.45.1.windows.1`, Python `3.12.10`, uv `0.9.18` tại `.tools/bin/uv.exe`, Node `24.13.0` LTS, npm `11.6.2`, SQLite `3.49.1` có FTS5. Ổ F còn khoảng 38,7 GiB tại lúc chạy gate. Đã tạo và ghi repo local, bind thử được TCP trên `127.0.0.1:8010` và `127.0.0.1:5178`, rồi giải phóng hai cổng.

## Kiểm thử ngày 2026-12-16

| Vị trí | Lệnh | Kết quả |
|---|---|---|
| Root | `uv sync --locked` | Exit 0, 42 gói được kiểm theo lock. |
| Root | `uv run --locked --offline pytest -q` | Exit 0, 23 pass, 0 fail/skip. Health, ban đầu tắt demo, deny peer/origin/auth, assignment PM/SUP, schema, outbound guard, SQLite temp và ownership. Một cảnh báo deprecation của Starlette TestClient với HTTPX. |
| Root | `uv run --locked --offline ruff check .` | Exit 0. |
| Root | `uv run --locked --offline mypy` | Exit 0, 19 file Python. |
| Root | `uv run --locked --offline python scripts/export_contracts.py --check` | Exit 0, 19 JSON Schema, OpenAPI và registry đồng bộ. |
| `ui` | `npm ci --no-audit --no-fund` | Exit 0, 27 gói. |
| `ui` | `npm run test` | Exit 0, 1 pass, 0 fail/skip. AJV chấp nhận fixture và từ chối field action ngoài hợp đồng. |
| `ui` | `npm run typecheck` và `npm run build` | Cả hai exit 0. |
| RC4.1 FULL | `uv run --offline --no-project --with openapi-spec-validator==0.7.2 --with PyYAML==6.0.5 python -X utf8 verify.py` | Kiểm tĩnh exit 0, 900 examples, 49 scenarios, 347 operation BE tham chiếu, 42 Web và 33 Mobile. |

Các ca hồi quy được chạy RED trước GREEN cho timestamp, scope/entity, provenance, bearer, fact thiếu và draft boolean. Review trực tiếp theo Prompt 00, authorization và ranh giới sở hữu file. Các lệnh tái chạy và khởi động loopback ở [README](../../README.md). Kiểm tra checkout sạch và xác nhận worktree gắn với SHA được ghi trong báo cáo bàn giao cho chủ dự án.

## SHA-256

| Tệp hoặc tập tệp | SHA-256 |
|---|---|
| `uv.lock` | `c8d20625293efa2555045fa2bb2d4915e5c2e73410723c4335a1e7b2ea287e13` |
| `ui/package-lock.json` | `00bcfde39841d0e1715befd70f56d00a45c3837ba286ff92778225c739863775` |
| `contracts/http.openapi.json` | `9e037d15c85d05ec88be381cf8c40987433685f28186ccd2060a63b11e8a537c` |
| `contracts/registry.json` | `4f05cad6a14e0aa769cb3565cc0567cf7fdbde478dcfc572d46b5977921ef074` |
| Toàn bộ 25 JSON dưới `contracts/` | `4e1c389870d96d0d15718566973e85fe50183ee08e3b0b65728fe0bd0faa9584` |

Hash tập contracts dùng UTF-8, mỗi dòng là hash hex thường, hai dấu cách, path tương đối kiểu POSIX, LF. Thứ tự theo path. ZIP prompt và 49 locator khớp [source manifest](../blueprint/source-manifest.json).

## Trạng thái tích hợp

Setup chạy offline và chi phí AI 0 VND. Phiên demo chỉ cấp theo cấu hình, có hai role fixture từ server. Capability nghiệp vụ mặc định unavailable. RC4.1 là `PROPOSED`. Checkout BE độc lập là `MISSING_SOURCE`, OpenAPI BE là bản tham chiếu `355e70da`. Triển khai thật, quyền truy cập theo hồ sơ, auth exchange, khả năng provider và routing đều chưa xác minh. Kiểm tĩnh RC4.1 xác nhận cấu trúc tài liệu. Các bước 01–08 chờ phiên được giao riêng.

## Worktree và prompt

Lấy SHA baseline tại repo Tommy bằng `git rev-parse 'tommy-local-baseline-v1^{commit}'`. Worktree sibling tại `F:\FE_web\TOMMY_CODEX_WORKTREES`, với branch `tommy/<thư-mục>`. Native tool gắn với checkout của phiên tại `F:\TOMMY`, nên dùng Git worktree thủ công để đặt đúng repo, path và branch. Mở đúng thư mục worktree khi bắt đầu phiên lane và đối chiếu `AGENTS.md`. Từ mỗi root dùng uv local tuyệt đối ở trên hoặc uv trên PATH và môi trường `.venv` riêng. Chạy `npm ci --no-audit --no-fund` từ `ui` của worktree khi cài lại dependency UI. SQLite test dùng thư mục tạm riêng.

| Thư mục | Prompt trong ZIP |
|---|---|
| `01-core` | `01-AI-CORE.md` |
| `02-knowledge` | `02-RAG-KNOWLEDGE.md` |
| `03-intelligence` | `03-RULES-SKILLS-WORKFLOWS.md` |
| `04-tools` | `04-TOOLS-INTEGRATIONS.md` |
| `05-ui` | `05-FRONTEND-STUDIO.md` |
| `06-evaluation` | `06-EVALUATION-SECURITY.md` |
