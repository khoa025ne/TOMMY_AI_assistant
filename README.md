# RoadGuard Tommy AI

Nền tảng cục bộ cho trợ lý Web GUIDE/ASSISTANT của PM và SUP. [Bàn giao Setup](docs/handoffs/setup.md) ghi kết quả kiểm thử. [AGENTS.md](AGENTS.md) và [ownership](docs/ownership.yaml) áp dụng cho từng worktree.

## Chạy baseline

Yêu cầu Python 3.12, uv 0.9.18, Node 24 LTS và npm. Từ root Tommy, nếu uv chưa có trên PATH, cài local một lần:

```powershell
python -m pip --isolated install --index-url https://pypi.org/simple --only-binary=:all: --target .tools uv==0.9.18
$tommyUv = (Get-ChildItem -LiteralPath .tools -Recurse -Filter uv.exe | Select-Object -First 1).FullName
& $tommyUv sync --locked
& $tommyUv run --locked --offline pytest -q
& $tommyUv run --locked --offline ruff check .
& $tommyUv run --locked --offline mypy
& $tommyUv run --locked --offline python scripts/export_contracts.py --check
& $tommyUv run --locked --offline python -m tommy
```

API tại `http://127.0.0.1:8010/healthz`. Một terminal khác chạy `npm ci --no-audit --no-fund`, `npm run test`, `npm run typecheck`, `npm run build` và `npm run dev` từ `ui`. Studio tại `http://127.0.0.1:5178`. Khi cần kiểm hợp đồng phiên demo, đặt `TOMMY_LOCAL_DEMO=1` trong process trước khi khởi động API. Xem [hợp đồng HTTP](docs/blueprint/contracts.md) về origin và bearer local.
