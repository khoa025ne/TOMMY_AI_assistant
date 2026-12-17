# TOMMY — NGUỒN TRI THỨC SOP CHÍNH THỨC CẦN CUNG CẤP

- **Repository**: `https://github.com/khoa025ne/TOMMY_AI_assistant` (`tommy/07-integration`)
- **Verified Code Commit SHA**: `a5209f26912f175588b18336189cd55447739546`
- **GitHub Actions CI Run**: `50130474749` (`https://github.com/khoa025ne/TOMMY_AI_assistant/actions/runs/50130474749`)
- **Candidate Image ID**: `sha256:15922cb4da1cb10ad285a795ef12fd9102646434575448b1a66017efa24b5fb5` (`90,112,584 bytes`, Debian 13.8 Trixie, `USER 10001:10001`, `org.opencontainers.image.tommy.schema="0002_integration"`)
- **Archive SHA-256**: `689478aebf78ffe777848b63b056c39532ecf646c0d4a5d695e653b5434d9225` (`registry_digest: null`, `NOT_PUBLISHED`)
- **Artifacts**: `tommy-l2-evidence` (`17151359277`, SHA-256 `886aa6d47013bad2b171d7fa69dc103781a3e14a6f53604502e7eb4ac3a429d7`) · `tommy-api_ci-qa.cyclonedx.json` (`17151024719`, SHA-256 `e427df99fefa568d0fd6f499ba4e2802558baceb92925197a386b1ae9f6a805c`)
- **AI Model & QA Cost**: `pandaka/deepseek-v4.1-flash-1017` · **`0 VNĐ`** (`ai_calls_incurred = 0`)


- **Trạng thái**: **`BLOCKED_KNOWLEDGE`** (DEMO KB bị khóa cứng ở `server` profile; pipeline `src/tommy/knowledge/` đã PASS 100% fixture tests).
- **Danh mục tài liệu Hoàng Hải cần Knowledge Owner / BA bàn giao**:
  1. Quy trình chuẩn (SOP) tạo & phê duyệt kế hoạch khảo sát Drone (PM & SUP).
  2. Quy chuẩn phân loại lỗi mặt đường, tiêu chí nghiệm thu & điều kiện hoàn thành dự án.
  3. Quy định phân quyền upload dữ liệu Mobile/Web và xử lý bằng chứng sửa chữa.
  4. File `manifest.json` khai báo `source_id`, `version`, `effective_date`, `allowed_roles` (`PM`/`SUP`), `approval_owner`, `status: "approved"`, `sha256`.
- **Kích hoạt**: Build `knowledge.db` offline (`0 VNĐ`), kiểm thử ACL/untrusted/prompt-injection bằng `tests/knowledge/`, đưa vào volume trong cửa sổ bảo trì và xác nhận `/readyz` trả `knowledge_approved: true`.
