# Kiến trúc modular monolith

Phiên bản 1.0 · 2026-12-16. Nguồn: Prompt 00 §B–E, [hợp đồng](contracts.md), [ownership](../ownership.yaml).

```mermaid
flowchart LR
  UI[React Studio] --> HTTP[FastAPI]
  HTTP --> CTX[Phiên và context đã xác minh]
  CTX --> CORE[Turn Orchestrator]
  CORE --> PLAN[Intelligence]
  CORE --> RAG[Knowledge]
  CORE --> TOOL[Tool ports]
  CORE --> MODEL[Model port]
  CORE --> DB[(SQLite cục bộ)]
  TOOL --> LIVE[RoadGuard và routing bị khóa]
```

Setup cung cấp package, app factory, schema, loopback và phiên DEMO tối thiểu. Các khối nghiệp vụ trong sơ đồ là ranh giới sẽ được ghép ở 07. Mỗi lane có namespace riêng, chỉ phụ thuộc contracts trong lúc phát triển song song. Composition và vòng đời service do 07 quản lý.

| Thành phần | Lựa chọn và lý do |
|---|---|
| Runtime | Python 3.12, FastAPI và Pydantic cho HTTP/schema, Uvicorn cho loopback. HTTPX dùng ASGI/mocks và adapter về sau. |
| Data | SQLite cục bộ, SQLAlchemy với WAL, foreign keys, busy timeout 5000 ms, giao dịch ngắn. Alembic pin cho migration; 01 sở hữu revision nội bộ, 07 ghép cây và kiểm up/down. DB riêng theo lượt chạy/worktree. |
| Search | SQLite FTS5 đã có trong Python hiện tại, fallback keyword ghi rõ khi thiếu. NumPy dùng cho so khớp vector nhỏ tùy chọn. PyYAML safe loader cho manifest. |
| Studio | React 19, TypeScript, Vite. AJV và format validator dùng JSON Schema chung. Script test dùng Node test runner. |
| Dev | uv + pytest + Ruff + mypy + jsonschema. Lock chung; thêm dependency cần CR. |

SQLite chỉ giữ hội thoại đã tối thiểu hóa, tri thức có phép và audit/usage đã lọc. Không sao chép database RoadGuard. PostgreSQL/pgvector là đường chuyển đổi khi có số đo concurrency hoặc kích thước corpus phù hợp. HTTPX đáp ứng interface adapter tối thiểu với mock transport; việc chọn SDK chờ hợp đồng provider. LangChain, LiteLLM, Redis và vector DB riêng chưa cần cho baseline.
