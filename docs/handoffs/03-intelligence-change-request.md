# CR-03 — định danh nguồn, giới hạn truy xuất và chứng cứ GUIDE

Lane 07 xác nhận khi ghép với 01/02/04. Mốc 08 cần nguồn, quyền và opt-in mới để xác minh live.

| Thiếu ở hợp đồng 1.0.0 | Thay đổi đề xuất | Tác động và kiểm thử |
|---|---|---|
| Setup manifest có source IDs chứa `(pm)`, `(sup)`, `(drone)`. `Identifier` wire từ chối dấu ngoặc. | Thêm `SourceIdentifier` cho các trường chứa source ID, giữ giới hạn 128 ký tự và cho phép dấu ngoặc, hoặc chuẩn hóa alias dùng chung tại 02/07 với mapping hai chiều từ manifest. Với cách đổi type, regenerate schema theo quy trình 07. | Các ID cũ vẫn parse. Round-trip ID manifest có ngoặc qua citation, plan và chứng cứ GUIDE. Các ID actor, project, action và URL vẫn dùng validator hiện tại. |
| `SkillPlan.source_ids` đề xuất danh sách tài liệu, `RetrievalQuery` chỉ khóa version và applicability. | 07 xác minh 02 có cách lọc allowlist nguồn trước chấm điểm và xuất kết quả. Nếu chưa có, bổ sung `RetrievalQuery.source_ids` có giới hạn, ghép từ plan và giao với catalog đã duyệt theo actor. | Test nguồn cùng version khác ID, ngoài role và lẫn CURRENT/PROPOSED đều bị loại. Test truy xuất chỉ sau khi mọi điều kiện catalog và capability đạt. |
| `GuideEvidence` mang scope, ID, kind, thời gian và nguồn. Ý nghĩa receipt theo actor/session/entity/course/version/predicate cần attestation từ server. | 07 ghép adapter xác thực `GuideVerifier` với store và đường đọc có thẩm quyền. Giữ kiểm chứng predicate, thời hạn, replay và project revision. Nếu không thể ràng buộc bằng store tin cậy, đề xuất một receipt ID opaque do server cấp mang các ràng buộc đó. | Test cách ly role, actor, phiên, project, entity, revision và course version. Click hoặc id hợp lệ về hình thức không làm hoàn thành. |

Lane 03 dùng các ID tương thích wire làm gợi ý plan, giữ ID gốc ở metadata workflow. Catalog Setup chưa duyệt ingest runtime. Hai khóa production giữ trạng thái unavailable cho tới khi có chứng cứ tương ứng.
