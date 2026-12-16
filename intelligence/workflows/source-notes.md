# Nguồn course PM và SUP

`pm.yaml` và `sup.yaml` liệt kê màn semantic và mức xác nhận của snapshot CURRENT. Các module hiện giữ trạng thái chưa khả dụng. Route, service caller, schema tham chiếu và nhãn UI có chứng cứ tĩnh. Quyền theo hồ sơ, triển khai BE, mapping action runtime và luồng chứng cứ xác nhận chuyển trạng thái còn thiếu. Không có checkout BE độc lập. Xem [business map](../../docs/blueprint/business-map.md) và [source manifest](../../docs/blueprint/source-manifest.json).

Chứng cứ của thao tác cần do server kiểm quyền và đối soát action, hồ sơ, nguồn và phiên bản. Ví dụ, bài tạo dự án cần bản đọc lại dự án đã tạo. NORMAL cần phiên bản phương án, lượt nộp Crew, quyết định PM từng hạng mục và xác nhận cuối SUP tương ứng. Fast Track giữ PM làm thẩm quyền xác nhận cuối theo WF08, thông báo SUP còn gap. Các nhánh chỉ áp dụng khi điều kiện từng hồ sơ thỏa mãn. Công việc độc lập có thể chạy song song. Timeline cần trạng thái có nguồn của từng hồ sơ.

## Mobile và luồng gián tiếp

- OP nhận công việc và nộp bộ dữ liệu. Biên nhận và bản đọc lại xác nhận tình trạng bộ dữ liệu. Vị trí OP và việc OP đã trở về cần nguồn riêng.
- Crew thực hiện, đo và nộp chứng cứ. Đồng bộ offline hoặc upload tệp là tín hiệu kỹ thuật. Lượt nộp hợp lệ cần receipt/readback đúng lượt và hạng mục.
- Reporter nộp hoặc bổ sung chứng cứ và theo dõi Case. Xác minh, kết luận Defect và quyền thao tác vẫn theo quy trình Web có phân quyền.

## RC4.1 PROPOSED

`rc41.get-rc4.1.md`, `rc41-web.web.openapi.yaml`, `rc41-mobile.mobile.openapi.yaml` và `rc41.rc4-be-b1.md` đặc tả các thay đổi đề xuất về policy/revision, chuyến bay nhiều chặng và độ phủ, inbox theo khung hình, duyệt và giao trọn gói NORMAL, attempt review và final confirmation. Các module CURRENT vẫn cần xác minh riêng. Nguồn RC4.1 ở đây dùng để giải thích đề xuất.

Fixture course nằm trong `tests/intelligence/fixtures/guide/`. Nguồn `demo.guide.pm` và `demo.guide.sup` cùng event `demo_event` dành cho lớp kiểm thử DEMO.
