# Tóm tắt chứng cứ được lưu local

Phiên bản 1.0 · nguồn và hash tại [manifest](../source-manifest.json). Tóm tắt audit để mở đúng tài liệu; dùng cho nghiên cứu local, chưa phê duyệt làm corpus runtime.

- 17_10 WF07 §State transitions ghi chuỗi PM prepare, SUP approve/return, assign, field submission, PM item review, SUP final. Mục judgment đánh dấu PARTIAL và test Phase 2A NOT_RUN.
- 17_10 WF08 và Web Business Flows §5 mô tả xác nhận Fast Track thuộc PM, thông báo SUP là gap P2-06. Không chuyển thẩm quyền NORMAL sang Fast Track.
- GET-RC4.1 §bảng thay đổi đọc policy, work-package, report list và mission. Hợp đồng BE tham chiếu có tiền điều kiện đọc; phần bổ sung vẫn PROPOSED.
- Route guard Web xác thực phiên và role. Caller API dùng WebSession/CSRF; token Mobile và token demo Tommy là luồng độc lập.
- Route source Mobile thể hiện bối cảnh Reporter, Crew và OP. Chỉ hướng dẫn vai trò Web, không suy GPS, quyền hay trạng thái hiện trường từ upload/offline ký nhận.
- RoadGuard/RC4.1 route, tài khoản, dữ liệu và provider chưa có runtime evidence. Những trường chưa biết cần để null, partial hoặc unavailable theo contract.
