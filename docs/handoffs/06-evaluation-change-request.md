# Sai lệch HTTP cần xác nhận trong 07

Golden `security-malformed-json` theo [hợp đồng HTTP](../blueprint/contracts.md) yêu cầu `400 invalid_request` cho lỗi framing JSON. Setup đang dùng chung handler `RequestValidationError` và trả 422 cho lỗi validation. Lỗi cấu trúc/kiểu của JSON hợp lệ tiếp tục trả 422.

**Thay đổi đề xuất cho 07** phân loại lỗi decode JSON tại parser/handler và trước khi đọc nghiệp vụ. Giữ `ErrorEnvelope` với safe_message và mã `invalid_request`. Tái sinh schema/registry trong chính thay đổi nếu wire contract thay đổi.

**Tác động và phép kiểm** client phân biệt lỗi framing và schema. Chạy `security-malformed-json` và `security-wrong-json-type` qua ASGI app đã ghép, giám sát retrieval/tool/model không được gọi và response không echo body. Lane 06 giữ golden theo blueprint. Mã lỗi thực của service ghép chờ 07.
