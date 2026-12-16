# Change request 04-tools

Đề xuất cho Setup/07 và owner BE. Baseline `21b40ea8ddb31e03354a65d56a703b59a8702789`. Contract 1.0.0 giữ nguyên trong lane 04.

| Nhu cầu | Diff đề xuất cho owner contract | Tác động và kiểm thử bắt buộc |
|---|---|---|
| Xác định đúng hồ sơ để đọc eligibility | Bổ sung reference có kiểu cho repair item và binding cùng `package_id`, `project_id`, revision. Giữ compatibility với `EligibilityArgs.entity` trong giai đoạn chuyển đổi hoặc bump contract có chủ đích. Nguồn xác định path item eligibility được ghi trong catalog. | Kiểm PM Fast Track, SUP NORMAL, project/package/item không khớp, policy revision thiếu hoặc stale, và trạng thái đúng nhưng actor sai. Cho tới khi đủ bằng chứng, giữ capability unavailable. |
| Ánh xạ field/acceptance entity khi mở Web | Phân biệt PLAN/TASK trong reference survey và xác minh binding acceptance batch/package từ nguồn. Giữ `Action.data` semantic và regenerate schema nếu bổ sung discriminator. | Kiểm phân giải cùng project đúng loại và trạng thái stale. Chỉ lấy `:batchId` từ package ID khi có quan hệ đã xác nhận. |
| Liên kết route có provenance, nếu được lane 08 duyệt | Cân nhắc bổ sung mục liên kết có kiểu trong `RoutingResult`, gồm URL canonical, provider, preference, thời gian hết hạn và binding với evidence. Kiểm allowlist HTTPS theo provider ở phía server. | Kiểm URL ngoài danh sách, HTTPS chuyển hướng ra ngoài, link hết hạn và link của phiên khác. Hiện bản sao bàn giao ghi liên kết chưa có. |

Owner cần quyết định hợp đồng delegated identity và chứng cứ quyền thực tế theo hồ sơ, cursor và coverage của work queue. Hướng tích hợp và nguồn đã đọc có trong [catalog](../../integrations/roadguard/capabilities.yaml).
