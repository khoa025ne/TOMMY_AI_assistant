# Trải nghiệm Studio V1

Phiên bản 1.0 · nguồn Prompt 00 §B.6, Prompt 05, Skill Khoa và Hoàng Hải trong [source audit](source-audit.md).

Một surface trợ lý gồm hai mode, prompt mẫu theo role/context, thẻ tin nhắn/nguồn/hành động và tiến độ GUIDE có thể resume. Hiển thị partial, nguồn/link an toàn, retry/cancel, và copy bàn giao plain text. Xử lý disconnect without losing local unsent draft; chuyển project loại kết quả đến muộn. Render text mặc định, validate JSON schema và action trước preview/click. Thao tác thật diễn ra trong RoadGuard do người dùng có quyền thực hiện.

Playground và Developer Lab là vùng dev, tách quyền với trợ lý PM/SUP. Playground demo cần banner DEMO. Lab read-only, hiển thị trace có cấu trúc và chi phí unknown/estimate/report rõ ràng. Không lộ reasoning/prompt/secret; không kích hoạt paid eval từ UI.

Cam #f97316 cho trọng tâm, warm neutrals và chữ đậm tương phản, dark/light, keyboard, reduced motion và hit targets. Mật độ ưu tiên nhãn việc thực tế, bỏ nhãn trang trí. Studio có quyền sáng tạo trong khung này; V1 smoke chỉ có mount React, chưa triển khai màn task 05.
