# Đề xuất thay đổi hợp đồng truy xuất

**Owner xem xét** Setup / Lane 07.

Frozen `RetrievalPort.retrieve(query)` trả `list[EvidenceChunk]`. Một danh sách rỗng hiện có thể là không tìm thấy, index unavailable hoặc nhóm xung đột vượt ngân sách. Khi có đủ chỗ, Lane 02 trả cả nhóm và đặt cảnh báo tiếng Việt vào từng excerpt. CLI và lớp tích hợp có thể đọc `SQLiteRetriever.search(query)` để lấy trạng thái typed cục bộ. Core vẫn cần quy tắc đưa `conflict` thành phản hồi `partial`.

Đề xuất thêm kết quả typed gồm `status: found | no_evidence | conflict | unavailable` và `evidence: tuple[EvidenceChunk, ...]`, rồi cập nhật port và hợp đồng/schema cùng lúc trong 07. Có thể giữ adapter trả list khi chuyển đổi. Kiểm thử end-to-end cho hai nguồn đối nghịch, ngân sách chỉ chứa một phía, index thiếu và phản hồi CURRENT/PROPOSED.

`SkillPlan.source_ids` hiện không có trường tương ứng trong `RetrievalQuery`. Nếu integration cần truyền danh sách nguồn được ưu tiên, đề xuất trường `source_ids: tuple[Identifier, ...]` chỉ thu hẹp tập nguồn đã authorize. Kiểm quyền tiếp tục dựa trên actor, project, entity và revision từ trusted resolver.
