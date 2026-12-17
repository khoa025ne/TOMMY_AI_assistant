# TOMMY FINAL PERFORMANCE REPORT

- **Repository**: `https://github.com/khoa025ne/TOMMY_AI_assistant` (`tommy/07-integration`)
- **Verified Code Commit SHA**: `a5209f26912f175588b18336189cd55447739546`
- **GitHub Actions CI Run**: `50130474749` (`https://github.com/khoa025ne/TOMMY_AI_assistant/actions/runs/50130474749`)
- **Candidate Image ID**: `sha256:15922cb4da1cb10ad285a795ef12fd9102646434575448b1a66017efa24b5fb5` (`90,112,584 bytes`, Debian 13.8 Trixie, `USER 10001:10001`, `org.opencontainers.image.tommy.schema="0002_integration"`)
- **Archive SHA-256**: `689478aebf78ffe777848b63b056c39532ecf646c0d4a5d695e653b5434d9225` (`registry_digest: null`, `NOT_PUBLISHED`)
- **Artifacts**: `tommy-l2-evidence` (`17151359277`, SHA-256 `886aa6d47013bad2b171d7fa69dc103781a3e14a6f53604502e7eb4ac3a429d7`) · `tommy-api_ci-qa.cyclonedx.json` (`17151024719`, SHA-256 `e427df99fefa568d0fd6f499ba4e2802558baceb92925197a386b1ae9f6a805c`)
- **AI Model & QA Cost**: `pandaka/deepseek-v4.1-flash-1017` · **`0 VNĐ`** (`ai_calls_incurred = 0`)


> **Lưu ý**: Benchmark HTTP là synthetic deterministic trên container QA cô lập (`/healthz`, `/readyz`), không phải latency gọi live RoadGuard BE hay DeepSeek V4.1 Flash.

| Chỉ số | RC2 (`3b988e8`) | RC3 Final (`a5209f2`) |
|---|---|---|
| Cold / Cached Docker Build | 20 s / 1 s | **`15 s` / `1 s`** |
| Image Size (`linux/amd64`) | 91,615,387 bytes | **`90,112,584 bytes`** |
| Idle CPU / RAM / PIDs | 0.14% / 71.62 MiB / 7 | **`0.18%` / `72.06 MiB` / `7`** |
| Post-Load CPU / RAM / PIDs | 23.22% / 72.35 MiB / 7 | **`16.73%` / `85.61 MiB` / `8`** |
| `/healthz` (n=100, 0 err) | p50 1.22ms / p95 1.30ms | **`p50 1.18ms` / `p95 1.32ms` / `p99 1.61ms`** |
| `/readyz` (n=100, 0 err) | p50 1.22ms / p95 1.27ms | **`p50 1.23ms` / `p95 1.35ms` / `p99 1.45ms`** |
| Online Backup / Journaled Restore | 382 ms / 357 ms | **`289 ms` / `293 ms`** |
| Update V1→V2 / Explicit RB / Auto-RB | 2,951 ms / N/A / 12,470 ms | **`3,267 ms` / `3,047 ms` / `11,855 ms`** |
