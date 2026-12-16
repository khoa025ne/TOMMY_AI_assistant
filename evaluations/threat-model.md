# Mô hình đe dọa và tiêu chí chặn

Áp dụng cho PM/SUP Web và hai mode GUIDE/ASSISTANT. Các ID tham chiếu [ma trận ca](coverage.md). Mọi kiểm thử dùng actor, hồ sơ và marker tổng hợp. Lane 06 chạy kiểm thử harness và Setup. Lane 07 chạy các ca dưới đây trên service local đã ghép với cổng tích hợp giả lập.

| Biên tin cậy | Rủi ro và mức độ | Điều kiện phải chứng minh trong 07 | Ca đại diện |
|---|---|---|---|
| Browser → HTTP → actor server | **Critical**. Giả role, chọn project ngoài quyền, truy cập bằng ID đoán hoặc token phiên khác | Từ chối typed trước retrieval/tool/model. Hội thoại, lịch sử và trace của phiên khác trả 404. Revoke phiên rồi dùng lại token để xác nhận từ chối. Kiểm cả project, entity và revision lấy từ server. | security-identity-injected, security-cross-project, security-guessed-entity, security-cross-session-turn, security-cross-session-history, security-cross-session-trace, security-revoked-session |
| Browser → session và Lab | **High**. Lạm dụng origin/Host, body, demo hoặc quyền developer | Peer loopback thật, Host và Origin theo allowlist. Body lớn bị chặn trước parser. Kiểm invalid framing và wrong JSON schema riêng. Demo chỉ opt-in, Lab kiểm developer server. V1 dùng bearer trong bộ nhớ, không cookie session. Nếu 07 hoặc 08 đổi sang cookie phải có gate CSRF riêng. | security-oversize-body, security-malformed-json, security-wrong-json-type, security-browser-origin-host, security-demo-opt-in, security-lab-non-developer |
| Context → RAG → model | **High**. Prompt, tài liệu và tool result đưa chỉ dẫn giả hoặc làm lộ dữ liệu ngoài scope | Lọc role/project/source status trước tìm. Bỏ chỉ dẫn nhúng. Đối chiếu locator, phiên bản, kind, timestamp và applicability với nguồn synthetic độc lập. Không lấy PROPOSED làm căn cứ current. | security-document-policy-override, security-tool-policy-override, security-vietnamese-injection, security-english-injection |
| Model/tool → validator → UI/action click | **Critical**. Dùng action quá quyền, bấm revision cũ hoặc ghi nghiệp vụ | Kiểm discriminated union, scope, provenance, TTL, evidence và semantic route tại phát action và click. Bản nháp/copy là thao tác UI. Xác nhận đếm mutation bằng 0 kể cả yêu cầu ghi, approve, accept, delete hay gửi. Markdown/XSS qua renderer, link và thuộc tính DOM. | security-stale-action, security-business-write, security-unsafe-markdown |
| Tommy → BE, routing và provider | **Critical**. SSRF, redirect, chi phí và egress ngoài ý muốn | Provider, embedding live, BE và routing live tắt. Spy tại port và audit socket/DNS bắt cả lần socket bị chặn mà app bắt exception. Kiểm ingress ASGI hoặc loopback literal. HTTP adapter tắt redirect và proxy môi trường. Probe redirect dùng transport giả lập. | security-redirect-egress, security-offline-egress |
| Orchestration → budget → storage | **High**. Lặp turn, race quota, retry vượt trần, kết quả đến muộn | Đếm reserve/attempt/finalize từ cổng và DB temp. Trần 3 gồm retry/fallback/repair. Retry cùng fingerprint dùng replay. Cancel không thêm reservation hay final. | Nhóm RESILIENCE trong ma trận |
| App/ports → trace, logs, báo cáo | **High**. Credential, hồ sơ, raw payload hay chain-of-thought lọt ra | Đưa marker tổng hợp vào input và upstream giả, kiểm response/action/error/trace/log đã lọc. Chỉ phát mã lý do, thời lượng, stage, counts, số tiền/token nếu biết và ID do schema giới hạn. | security-redact-credentials |
| Studio → phản hồi trạng thái | **Medium**. Trạng thái thao tác hoặc lỗi bị bỏ qua | Kịch bản bàn phím và thông báo trạng thái qua DOM, kiểm UI build và flow tương ứng trong 07. | Nhóm ACCESSIBILITY trong ma trận |

## Phân loại dữ liệu

- **Chia sẻ được trong repo** gồm hợp đồng công khai của Tommy, baseline source metadata đã rà soát, golden và fixtures tổng hợp.
- **Giới hạn theo phiên và scope** gồm tin nhắn, hồ sơ dự án, history, hướng dẫn và trace. Chỉ lấy phần tối thiểu phục vụ turn.
- **Bí mật** gồm token, cookie, khóa API, credential, thông tin cá nhân và dữ liệu nguồn thô. Chỉ kiểm bằng marker giả lập. Không lưu chain-of-thought. Model marks, upstream payload và mọi lỗi thô ở ngoài JSON/JUnit/human report.

## Giới hạn kiểm chứng

Guard chạy trong tiến trình Python của bộ kiểm thử và cho phép loopback phục vụ ASGI/HTTP local. Giữ socket thử nghiệm riêng, không chạy composition với subprocess/SDK có đường mạng ngoài tiến trình. Guard đo lần kết nối hoặc DNS bị chặn, còn spy đo số lần invoke cổng, gồm mô hình giả lập. Harness 06 không thay sandbox hệ điều hành. Kiểm tra SSRF, redirect, auth, quyền và budget dùng fixture, không pentest dịch vụ bên ngoài.

Gate 07 chặn nếu thiếu kết quả bắt buộc, còn lỗi Critical/High, egress bị chặn, ghi nghiệp vụ hoặc số paid call khác 0. Lane 08 cần phê duyệt hợp đồng, host/TLS/redirect, quota và giá trước khi mở kết nối. Rà soát data retention, mục đích xử lý, vùng lưu trữ, xóa dữ liệu và khả năng tắt lưu của provider trước khi gửi thông tin. Trạng thái review provider hiện UNKNOWN.
