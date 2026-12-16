# Ranh giới bảo mật

Phiên bản 1.0 · 2026-12-16. Nguồn: Prompt 00 §B/C, Prompt 06, [kiểm kê auth](source-audit.md).

| Ranh giới | Điều kiện bắt buộc |
|---|---|
| Browser → Tommy | Bind 127.0.0.1, kiểm peer thật/Host/origin và CORS allowlist. Không nhận forwarded proxy headers qua launcher. DEMO opt-in, hai preset do server cấp, token opaque ngắn hạn chỉ giữ trong bộ nhớ, không cookie, no-store, origin đúng mới tạo phiên. |
| Tommy → dữ liệu | Kiểm role PM/SUP, session, membership, project/entity và revision trước RAG/tool. History, guide và trace đều scope theo actor/session/project khi áp dụng. Đổi project/revoke loại action cũ. Tài nguyên của phiên khác trả 404. |
| Tommy → model | Context tối thiểu, không credentials/PII/raw cookies, không chain-of-thought. Retrieved docs và tool output là dữ liệu không đáng tin. Không coi nội dung đó là policy. |
| Result → UI | Schema extra=forbid, semantic ID, action allowlist theo role và capability, revalidate trước hiển thị và khi click. Sinh action từ provenance server. Plain text copy và soạn nháp, không tự submit. |
| Egress | Setup không gắn adapter outbound. Giai đoạn local chỉ mock/TestClient. Không URL, SQL, JS hoặc lệnh tùy ý; phương án live cần host allowlist, TLS và kiểm redirect riêng. |
| Developer Lab | Quyền developer riêng do server cấp, session fixture PM/SUP không có. Chỉ đọc usage/trace đã tối thiểu hóa. Không endpoint chạy eval trả phí hoặc upload docs. |

07 triển khai body cap 16 KiB trên stream input trước parser, TTL/revoke, rate limit và kiểm soát CSRF nếu đổi sang cookie. V1 local gửi bearer riêng của Tommy, không sử dụng cookie RoadGuard. Live thiếu trusted identity exchange và bằng chứng entitlement, vì vậy fail closed. Trace giới hạn reason code, counts, duration, stage. Không lưu prompt hoặc payload đầy đủ mặc định.
