# Quyết định Setup

Phiên bản 1.0 · nguồn Prompt 00/01–08, audit ngày 2026-12-16. Đây là các quyết định kỹ thuật của Setup, chưa là xác nhận chính sách triển khai RoadGuard.

- D01 — Đọc landing merge làm snapshot chính vì chứa code Web hiện dùng trong hồ sơ và bộ spec RC4.1 copy. Giữ main cũ, Mobile và BE ref tách provenance. Nguồn raw nằm ngoài repo.
- D02 — Freeze Pydantic máy sinh schema và OpenAPI. TS tiêu thụ schema canonical qua validator, không tự viết một bộ wire types cạnh tranh. Bất kỳ thay đổi tương thích/phá vỡ wire đi qua CR và 07.
- D03 — Sync `IntelligencePort.plan` vì chỉ lập kế hoạch cục bộ. Tất cả cổng IO async; Guide thuần tính toán, persistence riêng. ModelRequest chỉ chuyển tool IDs canonical sang adapter để chọn schema.
- D04 — Demo token riêng, phiên 30 phút, giới hạn 64, in-memory, hai role fixture. Chọn fetch POST SSE và non-stream POST chia sẻ execution khi 07 wire. Setup trả unavailable cho cả hai.
- D05 — SQLite engine nhận path tường minh của caller. Cây migration tổng hợp được ghép ở 07 sau khi có schema lane; không dùng revision giả.
- D06 — uv 0.9.18 local, Python 3.12.10, Node 24 LTS và npm. Dùng bốn cổng Python (test/lint/type/schema) và ba cổng Studio.
- D07 — Git worktree thủ công từ tag ở sibling parent vì native tool gắn theo checkout của phiên hiện tại, chỉ cho chọn ref và không cho chọn repo, branch hoặc path. Phiên hiện tại mở ở `F:\TOMMY` ngoài repo.
