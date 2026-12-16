# Bàn giao Lane 02 · Knowledge và Hybrid RAG

**Trạng thái `PARTIAL`** trên `tommy/02-knowledge`. Triển khai và nghiệm thu DEMO đã xanh. Commit local còn bị chặn bởi quyền ghi Git metadata. HEAD vẫn là baseline `21b40ea8ddb31e03354a65d56a703b59a8702789`. Diff nằm trong worktree được giao.

## Phạm vi nguồn

- Audit từ manifest Setup đã ghim SHA-256 ghi 49 nguồn `research_only`, gồm 36 snapshot CURRENT và 13 PROPOSED. Corpus runtime được duyệt có **0 nguồn, 0 chunk**. Manifest mặc định tại `knowledge/manifest.json`. RC4.1 là PROPOSED. Checkout BE độc lập vẫn `MISSING_SOURCE`.
- Nguồn có thể đưa vào vòng duyệt là bản xuất đã lọc từ quyền và workflow PM/SUP Web 17_10, các operation OpenAPI tham chiếu, và tài liệu RC4.1 gắn PROPOSED. Cần owner xác nhận hash, version, ngày hiệu lực, locator logic, phân loại và scope từng bản xuất. Phiên bản deploy, entitlement hồ sơ, BE độc lập và chất lượng ngữ nghĩa đều chưa xác minh.
- Fixture có 8 tài liệu synthetic, 7 nguồn được index và 1 nguồn UNKNOWN bị loại. Tất cả citation từ fixture có `kind=fixture` và chỉ hiện với context DEMO. PDF/DOCX chưa có đầu vào được duyệt hoặc parser trong dependency hiện hành.
- Đã đọc Skill Khoa tại `F:\Fake_admin\Downloads\mobile\FE_Drone_Mobile\.agents\skills\khoa-roadguard-mobile\SKILL.md`. Skill không khai báo version, ghi Mineral Flow 02 ngày 13/12 và SHA-256 `f1f6f1dbb95deef2ab1c0dbf0b49ba8583462b832a3657f1fd7366b0db5d8ce6`. Đây là tham khảo Mobile UI.

## Giao diện và dữ liệu

| Thành phần | Điểm vào |
|---|---|
| `catalog.py` | `load_catalog(path, root, expected_sha256, demo=False)`. Digest catalog từ owner/trusted config. File UTF-8 được xác minh hash trước parse. Giới hạn file 2 MB, corpus 32 MB và giới hạn độ sâu/node. |
| `chunking.py` | `chunk_source(asset, target_chars=2000)`. Heading, bảng có header và điều kiện, steps/transitions, OpenAPI method/path/security và schema refs. Giới hạn 4.000 ký tự mỗi đoạn. Chunk ID băm source/version/locator/content. |
| `index.py` | `SQLiteKnowledgeIndex(db_path)`, `await index.rebuild(catalog, ...) -> RebuildResult`, `index.status(expected_catalog_digest=None)`. |
| `retrieval.py` | `SQLiteRetriever(index, expected_catalog_digest=..., embedding=None, rrf_k=60)`. `await retrieve(query)` dùng frozen `RetrievalPort`. `await search(query)` trả thêm trạng thái cục bộ. |
| `embedding.py` | `DisabledEmbedding()` cho frozen `EmbeddingPort`. `FixtureEmbedding(VectorConfig(...))` là vector băm phục vụ test thuật toán. Chế độ mặc định chạy keyword và thực hiện 0 cuộc gọi embedding. |

SQLite schema v1 có `state` giữ generation, catalog digest, chính sách chunk, phân vùng DEMO, vector config và `as_of`; `sources` giữ metadata đã duyệt; `chunks` giữ văn bản gốc, locator, heading, content hash và token đã gấp dấu; `vector_cache` giữ float32 little-endian đã chuẩn hóa theo content hash và config key gồm loại fixture, model, version, dimension. Timestamp citation lấy từ ngày hiệu lực của nguồn. Cache vector chỉ tái dùng trong cấu hình khớp.

Một transaction `BEGIN IMMEDIATE` thay nguồn/chunk thay đổi, loại nguồn đã rút, dọn cache và công bố generation. Re-ingest cùng manifest/config giữ generation. Lỗi giữa transaction giữ bản trước đó. Rebuild đồng thời có thể nhận lỗi retry khi generation đổi. Đổi schema cần rebuild vào file DB local mới từ catalog đã duyệt, xác minh status và chuyển đường dẫn bằng cấu hình. Để DB dưới thư mục local có ACL phù hợp và tách DB DEMO, runtime, worktree và lần kiểm thử. Retire loại dữ liệu khỏi index đang hoạt động. Bản sao DB và backup theo vòng đời lưu trữ của owner.

Core phải cung cấp `VerifiedContext` đã kiểm session, project, entity và revision. Retriever kiểm metadata role, actor, project/entity, version, hiệu lực và applicability trước khi nạp dữ liệu tìm kiếm, rồi kiểm lại trước khi phát evidence. Ngoài DEMO phải ghim digest của catalog đang được duyệt. FTS5 tạm chỉ chứa chunk đủ quyền trong lần truy vấn. Token fallback phát cảnh báo khi môi trường thiếu FTS5. So khớp exact code, tiếng Việt gốc/gấp dấu và một typo có từ neo. Vector fixture chỉ tham gia RRF giữa ứng viên đã khớp từ khóa. Mỗi excerpt có `untrusted=True`. Khi xung đột hoặc nhiều version cùng đủ điều kiện, chỉ trả cả nhóm nếu tìm được từng phía trong ngân sách. Xem [CR về qualifier và source filter](02-knowledge-change-request.md).

## Lệnh local

Dùng `uv` trên PATH hoặc `F:/FE_web/RoadGuard_Tommy_AI/.tools/bin/uv.exe` theo Setup. Ví dụ PowerShell từ worktree:

```powershell
$env:UV_CACHE_DIR = "$PWD/.cache/uv"
$env:PYTHONUTF8 = "1"
$env:PYTEST_ADDOPTS = '-o cache_dir=.cache/pytest-02 --basetemp=.cache/pytest-02-tmp-' + [guid]::NewGuid().ToString('N')
uv run --locked --offline python scripts/knowledge/cli.py audit
uv run --locked --offline python scripts/knowledge/cli.py ingest --demo
uv run --locked --offline python scripts/knowledge/cli.py ingest --demo --apply
uv run --locked --offline python scripts/knowledge/cli.py status --demo
uv run --locked --offline python scripts/knowledge/cli.py search --demo "độ phủ"
uv run --locked --offline python scripts/knowledge/cli.py search --demo --proposed "PROPOSAL_MARKER"
uv run --locked --offline python scripts/knowledge/cli.py rebuild --demo --apply
uv run --locked --offline python scripts/knowledge/benchmark.py
```

`--db` đặt đường dẫn riêng. `--manifest` đi cùng `--manifest-sha256` do owner cấp, nguồn nằm dưới thư mục manifest. Chỉ `ingest/rebuild --apply` ghi DB. `search` CLI sử dụng actor DEMO, nhận `--role`, `--project`, `--version` và `--limit`. `status` chỉ xuất trạng thái, kích thước, số nguồn/chunk, generation, backend và cấu hình vector tương ứng. Chế độ `--fixture-vectors` chỉ dùng khi test DEMO.

## Nghiệm thu và benchmark

| Mã | Chứng cứ |
|---|---|
| RAG-01 | ID/locator ổn định; hash, path/symlink, parser và ngân sách; bảng có ngoại lệ; OpenAPI operation có security/schema refs. |
| RAG-02 | Re-ingest giữ generation, cập nhật thay đổi, xóa nguồn retire khỏi index/cache, đổi vector version làm mới. |
| RAG-03 | Exact enum, tìm có dấu/không dấu, câu hỏi tiếng Việt và typo có neo. |
| RAG-04 / 05 | Prefilter role/project/DEMO/version/date trước FTS, digest runtime bắt buộc, CURRENT và PROPOSED opt-in. |
| RAG-06 | Abstain khi thiếu chứng cứ; nhận diện nhóm nhiều version, chỉ trả đủ hai phía trong budget. |
| RAG-07 / 08 | Batch vector sai metadata/dimension/norm bị loại, FTS5 fallback có log, rollback qua trigger, bỏ kết quả từ generation bị retire giữa truy vấn. |
| RAG-09 / 10 | Socket/DNS guard ghi 0 lần gọi outbound trong rebuild/search; nội dung chèn chỉ dẫn được trả như dữ liệu và marker nguồn bị hạn chế không xuất hiện. |

Benchmark keyword trên SQLite 3.49.1, 14 câu đã gán đáp án độc lập. Recall@5 = 10/10 citation mục tiêu, 9/9 câu dương khớp chính xác tập citation, 5/5 câu âm abstain. Scaling dùng 5 warm-up và 30 truy vấn mã synthetic cho mỗi kích thước, đo thời gian retrieval end-to-end. Bảng là số đo một lượt trong sandbox này. FTS dựng lại trên tập được cấp quyền theo truy vấn nên chi phí tăng theo kích thước tập đó. Benchmark chỉ xác minh lexical retrieval với dữ liệu tổng hợp.

| Chunks | DB bytes | Top-1 đúng | p50 | p95 |
|---:|---:|---:|---:|---:|
| 100 | 106.496 | 30/30 | 4,86 ms | 5,41 ms |
| 1.000 | 733.184 | 30/30 | 30,47 ms | 40,77 ms |
| 10.000 | 7.077.888 | 30/30 | 195,68 ms | 277,73 ms |

| Gate offline | Exit | Kết quả |
|---|---:|---|
| `uv run --locked --offline pytest tests/knowledge -q` | 0 | 51 pass, 0 fail/skip |
| `uv run --locked --offline pytest -q` | 0 | 74 pass, 0 fail/skip; một cảnh báo Starlette TestClient từ baseline |
| `uv run --locked --offline ruff check --no-cache .` | 0 | Toàn repo Python |
| `uv run --locked --offline mypy --cache-dir .cache/mypy-02` | 0 | 25 file |
| `uv run --locked --offline python scripts/export_contracts.py --check` | 0 | 19 schema, OpenAPI và registry |
| `uv run --locked --offline python scripts/knowledge/benchmark.py` | 0 | Kết quả ở trên |
| `uv run --locked --offline python scripts/check_scope.py 02-knowledge` | 0 | 25 đường dẫn đúng ownership, ancestry khớp baseline |
| `git diff --check` | 0 | Diff tracked sạch lỗi whitespace |

RED của các cụm xác nhận module intake/index/retrieval/CLI còn thiếu. Review chỉ đọc bằng một subagent và đối chiếu trực tiếp tiếp tục tái hiện các lỗi digest trống, điều kiện sau bảng và trùng lặp khi đảo điều kiện. Cả ba regression đã GREEN. Kết quả tích hợp Core/Lab, corpus thật và embedding ngữ nghĩa còn chờ gate tương ứng.

**Blocker commit.** `git add -- <25 đường dẫn trong scope>` exit 1 vì sandbox từ chối tạo `F:/FE_web/RoadGuard_Tommy_AI/.git/worktrees/02-knowledge/index.lock`. Lệnh dừng trước khi stage và commit. Giữ nguyên diff để chủ dự án ghi từ môi trường có quyền. Sau khi commit local, xác minh tip bằng `git rev-parse HEAD` và `uv run --locked --offline python scripts/check_scope.py 02-knowledge --head tommy/02-knowledge`.
