# TOMMY KNOWLEDGE ONBOARDING GUIDE (PHASE F)

- **Commit SHA**: `dc674dcefac973517dc0396e839b5c4a4d89f1c2` · **CI Run**: `50129225645`
- **Trạng thái kho tri thức Production**: **`BLOCKED_KNOWLEDGE`** (pipeline đã hoàn thiện và PASS toàn bộ `tests/knowledge/` bằng fixture cô lập; DEMO KB bị khóa cứng ở `server` profile; chờ Owner/BA Hoàng Hải cung cấp bộ SOP chính thức).

## 1. Kiến trúc Knowledge Pipeline đã kiểm chứng (`src/tommy/knowledge/`)
- `catalog.py`: quản lý manifest, SHA-256 digest, version, approval status, ACL (`PM`/`SUP`), nguồn `approved` vs `untrusted`/`restricted`.
- `chunking.py` & `index.py`: tách đoạn có provenance (source ID, section, version) và lập chỉ mục SQLite FTS5.
- `retrieval.py`: truy xuất theo role & ACL, lọc tài liệu `untrusted`/`retired`, phát hiện xung đột phiên bản (`conflict-v1.md` vs `conflict-v2.md`), gắn trích dẫn bắt buộc.
- `local_cli.py`: công cụ dòng lệnh nạp/kiểm tra/retire kho tri thức cục bộ (`0 VNĐ` API AI).

## 2. Quy trình nạp kho SOP chính thức Hoàng Hải (khi BA/Owner cung cấp)
1. **Chuẩn bị gói tài liệu nguồn** (Markdown/UTF-8, không chứa PII/token/mật khẩu) kèm file `manifest.json` khai báo từng tài liệu: `source_id`, `title`, `version`, `effective_date`, `allowed_roles` (`["PM"]`, `["SUP"]`, hoặc `["PM","SUP"]`), `approval_owner`, `status: "approved"`, `sha256`.
2. **Kiểm tra & đánh chỉ mục offline** (0 VNĐ): chạy validator & builder trên môi trường staging để sinh `knowledge.db` mới và xác minh `expected_catalog_digest`.
3. **Chạy bộ test nghiệm thu bắt buộc**:
   - Xác minh PM không truy xuất được tài liệu chỉ dành cho SUP (và ngược lại).
   - Xác minh tài liệu `untrusted`/`retired` không xuất hiện trong kết quả retrieval.
   - Xác minh prompt injection nhúng trong tài liệu bị chặn bởi `tests/knowledge/` & `tests/test_tommy_v2_knowledge_and_prompt.py`.
4. **Kích hoạt & Rollback**:
   - Đưa `knowledge.db` đã ký digest vào volume dữ liệu trong cửa sổ bảo trì (đã dừng container) và kiểm tra `/readyz` chuyển `knowledge_approved: true`.
   - Nếu cần retire/rollback tài liệu, cập nhật `status: "retired"` trong manifest, rebuild `knowledge.db` và thay thế theo quy trình backup/restore có đối soát.
