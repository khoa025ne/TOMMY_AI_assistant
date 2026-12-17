# TOMMY PERFORMANCE & RELIABILITY REPORT (RUN 50129225645)

- **Commit SHA**: `dc674dcefac973517dc0396e839b5c4a4d89f1c2` · **CI Run**: `50129225645`
- **Môi trường đo**: GitHub Actions `ubuntu-latest` (`Linux 7.0.0-1020-azure x86_64`, `Docker 29.4.2`, `Compose v5.1.3`), container limit `2 GiB RAM`, `0 VNĐ` AI spend.
- **Lưu ý trung thực**: Các chỉ số latency dưới đây là benchmark deterministic HTTP trên container QA cô lập (`/healthz`, `/readyz`), không phải latency gọi live RoadGuard BE hay DeepSeek V4.1 Flash.

## 1. Bảng đo thực tế (tất cả thời lượng đo bằng đồng hồ monotonic `time.monotonic_ns()`)
| Hạng mục | Chỉ số đo được (Run `50129225645`) | Ghi chú |
|---|---|---|
| **Cold Docker Build (`linux/amd64`)** | **`15 s`** | Multi-stage `uv sync --frozen --no-dev` trên Debian 13.8 Trixie |
| **Cached Docker Build** | **`1 s`** | Layer cache `pyproject.toml` + `uv.lock` |
| **Image Size** | **`90,111,408 bytes`** (~85.9 MiB) | Nhỏ hơn 1.5 MiB so với RC2 Bookworm (`91.6 MiB`) |
| **Startup → Ready (3 cycles)** | `1635.25–1636.68 ms` (`/healthz`), `1637.78–1639.32 ms` (`/readyz`) | Không dùng sleep mù |
| **Idle Container Stats** | **`0.09% CPU`** · **`72.05 MiB / 2 GiB`** · **`7 PIDs`** | Ổn định, không rò rỉ tiến trình |
| **Post-Load Container Stats** | **`26.31% CPU`** · **`72.89 MiB / 2 GiB`** · **`7 PIDs`** | Tăng < 0.9 MiB RAM sau 200 req |
| **`/healthz` (n=100, errors=0)** | **`p50 = 1.74 ms`** · **`p95 = 2.02 ms`** · **`p99 = 2.22 ms`** · `max = 10.25 ms` | 0% error rate |
| **`/readyz` (n=100, errors=0)** | **`p50 = 1.81 ms`** · **`p95 = 2.04 ms`** · **`p99 = 2.15 ms`** · `max = 2.18 ms` | 0% error rate |
| **Online SQLite Backup (4 DBs)** | **`428 ms`** | `sqlite_online_backup_api` (`file:<db>?mode=ro`) |
| **Journaled Restore (4 DBs)** | **`438 ms`** | Bao gồm Phase A + durable `.tommy-restore-journal` + `fsync` |
| **Controlled Update (`V1 → V2`)** | **`4,649 ms`** | Stop + probe + backup + pull/start + readiness + smoke + post-probe |
| **Explicit Rollback (`V2 → V1`)** | **`4,230 ms`** | Stop + probe + start + readiness + smoke + post-probe |
| **Forced-Failure Auto-Rollback** | **`13,420 ms`** | Gồm timeout candidate lỗi + stop + auto-rollback + smoke |
