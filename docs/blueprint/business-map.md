# Bản đồ nghiệp vụ và điểm cần bằng chứng

Phiên bản 1.0 · 2026-12-16. Nguồn: 17_10 §02 Business Workflows 02–08, RC4.1 GET §bảng, [kiểm kê nguồn](source-audit.md).

| Mốc | Căn cứ snapshot 17_10 và source | RC4.1 đề xuất hoặc điều kiện cần xác minh |
|---|---|---|
| Dự án, tim tuyến, policy | Web PM/SUP có danh mục/dự án và Alignment. 17_10 WF02 mô tả phiên bản tuyến/segment và membership. | W02 trả trạng thái sẵn sàng kể cả chưa phát hành; W03–W05 khóa sửa độc lập; W06 giữ revision theo hồ sơ. Không suy quyền từ tên màn. |
| Phản ánh và xác minh | WF03 theo Reporter → evidence/IncidentCase, WF04 theo candidate → kết luận Defect. SUP có route cases trong snapshot Web. | Điều phối SUP về dự án, yêu cầu chụp bổ sung và PM kết luận xác minh theo Case là luồng cần kiểm exact authority và GET/DTO. |
| AI review | Web PM/SUP có AI inbox và màn review. WF04/WF05 tách AI candidate, kết luận và nguồn dữ liệu. | Inbox khung hình, quyết định theo khung và gộp/tách nguồn bản RC4.1 cần capability mới. Candidate không tự thành Defect. |
| Drone/độ phủ | Web có survey plan/task, Mobile OP nhận việc và tải dữ liệu. WF05 tách dataset, job và kết quả. | Chuyến nhiều chặng, coverage và bổ sung là thiết kế RC4.1. Upload không chứng minh OP đã trở về. Chỉ báo coverage khi có tử số/mẫu số và provenance. |
| Fast Track | WF08 mô tả policy và điều kiện chi tiết, PM final authority trong baseline nguồn và SUP informational có gap được ghi nhận. | B1/W01–W06 mô tả policy theo dự án, phép đo, revision và khóa đang dùng. Không tính eligibility từ nhãn lỗi hoặc riêng deadline. |
| NORMAL | WF07 mô tả PM lập phương án; SUP review; PM phân công; Crew nộp; PM hậu kiểm từng dòng; SUP final khi đủ. Web có proposals/assignment/acceptance. | RC4.1 cụ thể hóa duyệt/trả lại toàn gói, giao trọn gói, attempt review và final confirmation. Đọc lại package/line, phiên bản và điều kiện BE trước khi hướng dẫn thao tác. |
| Crew/Reporter/OP | Mobile có các nhóm route độc lập. Dữ liệu offline và upload cần receipt/readback. | Không dùng trạng thái thiết bị/sync để suy trạng thái nghiệp vụ, quyền đóng việc hoặc vị trí cá nhân. |

Một dự án có nhánh tùy điều kiện và việc song song. Quá hạn là thuộc tính thời gian, không tự kết thúc nhiệm vụ. Số 0 chỉ có khi nguồn đọc đã hoàn chỉnh và định nghĩa được mẫu số; thiếu dữ liệu, phân trang dở, stale và quyền bị từ chối có trạng thái riêng.
