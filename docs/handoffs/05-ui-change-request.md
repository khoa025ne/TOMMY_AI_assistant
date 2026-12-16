# Đề nghị hợp đồng cho lane 07

## Chứng cứ GUIDE trong phản hồi

- `TurnResponse.guide` dùng `GuideView`, chỉ chứa `progress_revision` và `completed_step_ids`. Schema `GuideProgress` có `completed[]` với scope, thời điểm và nguồn, nhưng OpenAPI 1.0.0 chưa có route đọc tiến độ và `GuideView` chưa mang chứng cứ.
- Đề xuất 07 thêm đường đọc `GuideProgress` có scope actor/session/project/course/version và trả bằng chứng đã được backend xác nhận, hoặc thiết kế trường chứng cứ chiếu theo scope trong `GuideView`. Regenerate schema nếu thay đổi hợp đồng. UI đã có consumer kiểm schema và đối chiếu actor, revision, course, scope, provenance, bước và nguồn.
- Nghiệm thu bằng case sai role/actor/project/revision, nguồn PROPOSED, chứng cứ DEMO trong phiên VERIFIED và click điều hướng. UI hiện render tiêu chí, mã bước máy chủ đã ghi nhận và thông báo khi thiếu chi tiết. Chứng cứ nhìn thấy trong Studio DEMO đến từ fixture riêng.

## Hủy trước khi client biết `turn_id`

- `POST /v1/turns/{turn_id}/cancel` cần ID máy chủ. SSE chỉ cấp ID ở sự kiện `start`. HTTP thường chỉ trả ID ở final. `client_turn_id` phục vụ dedup và không có cam kết bằng `turn_id`.
- Đề xuất 07 thiết kế cơ chế hủy theo `conversation_id` và `client_turn_id` đã xác thực, hoặc cơ chế cấp `turn_id` trước khi bắt đầu xử lý. Cần kiểm trước claim, trong lúc chạy, sau final, lặp lại, session khác và revision đổi. Studio đang abort chờ, bỏ final muộn và gửi hủy theo đường hiện có khi đã nhận ID. UI ghi rõ khi chưa xác nhận hủy từ dịch vụ.
