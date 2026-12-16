# Đề nghị bổ sung hợp đồng Core cho 07 và 08

Lane 01 giữ nguyên contracts 1.0.0. Các đề nghị dưới đây thuộc 07 và 08 sau khi review.

| Hợp đồng | Vướng mắc trong 1.0.0 | Thay đổi đề xuất và test |
|---|---|---|
| `ModelRequest` | Thiếu provenance do server xác nhận. Adapter fixture dùng riêng có thể nhận request có cùng shape ở hai môi trường. | Thêm provenance do server cấp hoặc một execution grant nội bộ trước provider. Test từ chối fixture trong phiên VERIFIED và mọi egress khi grant thiếu. Core hiện chỉ đi tới model trong phiên DEMO đã kiểm capability. |
| `EvidenceChunk`, `ToolResult` | Chunk không mang scope riêng. Page record và fact không có bằng chứng membership theo dự án. Tool result chỉ có scope của cả envelope và danh sách evidence ID, không map từng ID sang citation. | Bổ sung scope/provenance ở chunk và liên kết evidence → source/version/locator/as_of/project/entity ở tool envelope. Test một bản ghi trộn dự án bên trong envelope đúng scope và một fact có evidence của nguồn khác. Hiện cổng retrieval/tool chịu trách nhiệm xác minh membership khi tạo kết quả. Core lọc nguồn được plan duyệt, kiểm envelope, dự án và ID hồ sơ được nhắm đích. |
| `UsageReport.usage` | `Usage.model_attempts` bị giới hạn 0–3 cho một turn. Tổng nhiều turn có thể lớn hơn 3. `TraceMetadata` cũng không có trường token hoặc chi phí. | Dùng schema aggregate riêng với `Count`, khoảng thời gian, nullable tokens/cost và phân quyền developer. Test bốn turn, unknown token và lọc actor/session/scope. Giữ trần 3 trên usage từng turn. Hiện Core lưu usage và trace đã lọc để 07 đọc theo scope. |
| `RequestBudget` | Không có hook cho kích thước outbound thực tế, kết quả attempt hoặc accounting nhiều worker. | Khi được phép live, cân nhắc grant một lần chứa model/provider/version và estimate trước egress, kèm outcome và ledger bền vững dùng chung. Test restart, nhiều process, giá chưa biết và tránh đếm kép. Hiện Core bảo lưu theo trần byte cấu hình và ghi outcome cục bộ. |

07 cập nhật Python, registry/schema liên quan và OpenAPI trong cùng thay đổi nếu chấp thuận đề xuất. Giá, quota và quyền dùng provider thật vẫn thuộc 08.
