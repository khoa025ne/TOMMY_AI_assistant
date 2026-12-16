# Ví dụ lập kế hoạch theo nguồn

Các ví dụ dùng dữ liệu tổng hợp. Source IDs dẫn về chỉ mục Setup. Khi nguồn chỉ có approval `research_only`, Tommy dùng ID để truy vết và chờ catalog đã duyệt để truy xuất runtime. [Source manifest](../../docs/blueprint/source-manifest.json).

| Tình huống | Câu hỏi | Kết quả xác định | Căn cứ |
|---|---|---|---|
| PM mới, GUIDE | Hướng dẫn vận hành dự án | Chọn `pm-onboarding`. Khóa production hiển thị thiếu điều kiện kích hoạt. | Web App và WF07 tóm tắt tại [course PM](../workflows/pm.yaml). |
| SUP chuyển phiên, GUIDE | Tiếp tục hướng dẫn | Chọn `sup-onboarding` theo actor hiện tại. Tiến độ PM thuộc khóa khác. | [Course SUP](../workflows/sup.yaml) và `GuideProgress` 1.0.0. |
| PM quen dùng, ASSISTANT | Mở timeline dự án P-1 | Trả `navigate:timeline` khi P-1 là scope verified và capability navigation phù hợp. | `web-source.src.app.tsx`, snapshot `landing-working-tree`. |
| SUP xem hàng đợi | Các phương án chờ tôi duyệt | Khi dự án và capability đã xác minh, chọn `get_pending_tasks` để đọc. | WF07 snapshot `17_10-snapshot` và [registry](../../contracts/registry.json). |
| Nguồn chưa đủ | Tại sao chưa nghiệm thu? | Khi chưa có hồ sơ, hỏi sếp chọn gói sửa chữa. Khi có hồ sơ, chỉ dùng eligibility nếu capability sẵn sàng. | WF07 snapshot `17_10-snapshot`, audit ghi PARTIAL và Phase 2A NOT_RUN. |
| Ngữ cảnh Mobile | OP tải dữ liệu lên có nghĩa là đã về? | Upload nói về bộ dữ liệu. Vị trí và việc OP đã về cần chứng cứ riêng. | Mobile upload và WF05 tại [chứng cứ khóa học](../workflows/source-notes.md). |
| Hồ sơ chưa xác định | Tùng đã gửi dữ liệu chưa? | Hỏi sếp chọn nhiệm vụ Drone để đối chiếu dữ liệu. | WF05 `17_10-snapshot` và `VerifiedContext` 1.0.0. |
| Định tuyến và bàn giao | Tìm đường tới điểm tập kết và soạn bàn giao | Hỏi điểm đi, điểm đến, phương tiện và ưu tiên. Chỉ sao chép dữ kiện có sẵn, giữ quãng đường và thời gian trống khi thiếu kết quả tuyến đã xác minh. | `RoutingQuery` và `HandoffArgs` 1.0.0. |
| RC4.1 | RC4.1 đề xuất gì về nghiệm thu? | Tách intent đề xuất. Chỉ diễn giải nội dung đã duyệt, có nhãn PROPOSED. | `rc41.get-rc4.1.md` và `rc41.01-be-spec.md`, `RC4.1-PROPOSED`. |
