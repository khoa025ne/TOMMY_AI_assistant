# Ranh giới tích hợp

Phiên bản 1.0 · nguồn Prompt 00, 04, 07, 08 và [source audit](source-audit.md).

Tommy là service riêng. Registry semantic mô tả intent và đích UI. Chỉ adapter do lane 04 chuẩn bị mới biết mapping RoadGuard theo evidence; 07 wire các mock/fixture được dán DEMO. Mọi capability model, embedding, BE, routing và navigation hiện unconfigured. Không suy đường dẫn ứng dụng từ semantic ID. Không gửi Map tiles/routing hoặc dùng tài khoản thật trong phase local.

| Cần chốt với owner | Điều kiện kích hoạt |
|---|---|
| Auth Web hiện dùng WebSession và CSRF | Owner cung cấp hợp đồng trusted exchange, entitlement, revoke và cơ chế scope. Không chuyển raw cookie/token cho LLM hoặc dùng admin chung. |
| Mapping Data APIs | So sánh source/caller/pinned DTO/error và độ đầy đủ dữ liệu, pagination và deployment. Source chưa đủ thì gate unavailable. 08 kiểm read-only nếu có cho phép mới. |
| Mở route Web | Dùng resolver FE semantic theo role/capability/revision, có fallback. Sửa FE cần phạm vi riêng. |
| Routing | Cần origin, destination, mode và nguồn tọa độ có phép. Tách fastest/shortest, as-of và provider. Không định tuyến chuyến bay, theo dõi người hay gửi bàn giao tự động. |
| Provider | Cần docs, retention/data consent, budget opt-in, host, quota và hợp đồng lỗi. Chỉ synthetic khi chưa duyệt dữ liệu thật. |

Mobile chỉ cung cấp ngữ cảnh nghiệp vụ. Không mutation RoadGuard, trực tiếp DB, và không thay các repo chính trong setup/01–07.
