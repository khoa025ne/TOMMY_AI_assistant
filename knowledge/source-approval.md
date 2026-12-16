# Duyệt nguồn tri thức Tommy

Inventory Setup chứa 49 mục `research_only` (36 CURRENT theo snapshot, 13 PROPOSED). Manifest runtime mặc định có 0 nguồn và trạng thái chưa duyệt. Corpus DEMO gồm 4 tài liệu tổng hợp độc lập tại [knowledge/demo](demo/manifest.json), chỉ truy xuất trong dự án mẫu theo role.

## Bản tóm tắt đã lọc chờ duyệt

| Phạm vi đề nghị | Tóm tắt ở snapshot và locator nghiên cứu |
|---|---|
| PM, SUP — đăng nhập và role | Route Web phân vùng theo role và trạng thái đăng nhập. Quyền route không xác nhận quyền hồ sơ. `web-source.src.app.tsx`, dòng 119–174 và 178–230, snapshot `landing-working-tree`. |
| PM, SUP — khảo sát và bàn giao | Caller Web có các điểm đọc survey plans/tasks và chi tiết. Mobile thể hiện luồng upload OP. Dữ liệu tải lên không xác nhận OP đã về. `web-source.src.api.services.surveyplanningservice.ts`, dòng 93, 159–177, 215, snapshot `landing-working-tree`. `mobile-source.app.(drone).upload.tsx`, snapshot `khoa-working-tree`, chỉ ngữ cảnh gián tiếp. |
| PM, SUP — sửa chữa và nghiệm thu | WF07 mô tả các mốc PM chuẩn bị, SUP duyệt hoặc trả, giao việc, nộp hiện trường, PM xem item, SUP quyết định cuối. WF08 mô tả Fast Track riêng và ghi nhận khoảng trống thông báo SUP. `web-docs.docs.specs.17_10.02_business-workflows.07_normal-repair-and-acceptance.md` §State transitions và `web-docs.docs.specs.17_10.02_business-workflows.08_fasttrack-policy-and-confirmation.md`, snapshot `17_10-snapshot`. |
| PM, SUP — thay đổi RC4.1 | Đề xuất bổ sung đọc policy, work-package, danh sách report và mission. Giữ schema và điều kiện riêng cho PROPOSED. `rc41.get-rc4.1.md`, dòng 1–17 và bảng thay đổi, phiên bản `RC4.1-PROPOSED`. |

Sáu mục trên được đối chiếu SHA-256 cục bộ với [inventory ghim](../docs/blueprint/source-manifest.json). Bảng không chứa hồ sơ, tọa độ, tài khoản hoặc nội dung nhận dạng cá nhân. Nguồn độc lập BE, phiên bản triển khai và ngày hiệu lực nghiệp vụ vẫn chưa xác minh. Xem [audit locator](../docs/blueprint/source-audit.md).

## Xác nhận của owner

1. Chọn bản xuất đã lọc tiếng Việt/UTF-8 để lưu trong thư mục người vận hành quản lý ngoài Git. Giữ riêng bản raw. Owner xác nhận bản xuất không chứa bí mật, dữ liệu cá nhân hoặc hồ sơ thật.
2. Ghi mỗi `source_id` chính xác cả các dấu ngoặc trong ID nguồn, `version`, `format`, đường dẫn tương đối, SHA-256 của bản xuất, `locator` logic, `effective_at`, thời điểm hết hiệu lực nếu có, role và phạm vi project/entity/actor nếu cần. Dùng `classification=internal` hoặc `restricted`, giữ đúng CURRENT hoặc PROPOSED. Nguồn UNKNOWN không được truy xuất. Thu hẹp phạm vi trước khi ký duyệt.
3. Ghi thời điểm duyệt, người duyệt và ánh xạ SHA-256 bản gốc → SHA-256 bản xuất trong sổ phê duyệt của owner. Đặt `approval=approved` cho từng mục đã duyệt và `runtime_ingestion_approved=true` cho manifest. Tính SHA-256 manifest và giữ digest trong cấu hình do operator quản lý. CLI dùng digest nhập lại làm xác nhận thao tác của local operator.
4. Kiểm preflight với `audit`, đối chiếu nguồn, phạm vi, digest và generation. Sau đó mới dùng `ingest --apply`. Lỗi hash, path, format hoặc transaction giữ nguyên generation đã công bố. Để retire, đánh dấu `withdrawn` trong manifest thay thế và phê duyệt digest mới. Để rollback, owner phải phê duyệt lại manifest cũ và publish một generation mới. Quản lý bản sao/backup theo cùng chính sách thu hồi.

```powershell
$tommyPython = 'F:/FE_web/RoadGuard_Tommy_AI/.venv/Scripts/python.exe'
$env:PYTHONPATH = "$PWD/src"

& $tommyPython scripts/knowledge/cli.py audit
& $tommyPython scripts/knowledge/cli.py audit --db $kbDb --manifest $approvedManifest --manifest-sha256 $approvedDigest
& $tommyPython scripts/knowledge/cli.py ingest --db $kbDb --manifest $approvedManifest --manifest-sha256 $approvedDigest --confirm-owner $approvedDigest --apply
& $tommyPython scripts/knowledge/cli.py status --db $kbDb
& $tommyPython scripts/knowledge/cli.py retire --db $kbDb --manifest $approvedManifest --manifest-sha256 $approvedDigest --confirm-owner $approvedDigest --expect-generation $currentGeneration --apply
& $tommyPython scripts/knowledge/cli.py rollback --db $kbDb --manifest $approvedManifest --manifest-sha256 $approvedDigest --confirm-owner $approvedDigest --expect-generation $currentGeneration --apply
```

`$kbDb` là đường dẫn SQLite runtime do operator chọn. `$approvedManifest` và `$approvedDigest` được owner cấp cho lần publish tương ứng. Sau lần index đầu, thêm `--expect-generation $currentGeneration` cho mọi thay đổi, lấy từ `status`. Khi đổi digest công bố, cập nhật cấu hình read gate cùng đợt. Index cũ hoặc digest sai trả unavailable. Tích hợp RoadGuard thật và các khóa GUIDE cho production vẫn cần hợp đồng và entitlement được xác nhận riêng.
