# Chi phí và hiệu năng

Phiên bản 1.0 · 2026-12-16. Nguồn: Prompt 00 §B.4, Prompt 01/06, [contracts](contracts.md).

| Loại turn | Mục tiêu model call |
|---|---|
| Lệnh deterministic khớp chính xác, context hợp lệ | 0 |
| GUIDE có retrieval và chứng cứ | 1 |
| Truy vấn có đọc dữ liệu | 1–2 |
| Phức tạp, có tổng hợp/sửa lỗi xác thực | 2–3 |

Trần 3 attempts cho một turn, kể cả retry, fallback và repair. Giữ budget xuyên tool loop, reserve atomically trước attempt, cancellation chặn reservation mới. Mặc định baseline của contract: 8 tool calls, 2 tool rounds, 24.000 byte context input, 1.200 output tokens, 20 s. Ledger tùy cấu hình gồm VND mỗi lượt, user/ngày, user/tháng và tổng/tháng. Khi có trần tiền mà giá chưa rõ, từ chối reservation. Giá theo request hoặc token dùng Decimal chính xác và version/effective date, không sửa ngược usage.

Đếm riêng model attempt/success/failure, tokens, embedding, RoadGuard, routing, retrieval, cache hit và latency. Một lượt UI không tương đương một call model. Token thiếu để null. Estimated/reported cost để riêng. Giá 11,8 VND khuyến mãi và 16,9 VND gốc là tham chiếu từ ảnh được Prompt 00 mô tả, mốc ghi nhận 2026-12-16; ngày chụp/hết ưu đãi và billing thực tế chưa xác minh. Model ứng viên là ID opaque `levuphong2909/deepseek-v4.1-flash-1017`. Function calling/JSON mode là thông tin provider được dẫn lại. Base URL, context, tổ hợp capability và data policy đang UNKNOWN.

Mục tiêu 07: phản hồi nhập <100 ms, tác vụ điều hướng deterministic <300 ms chưa tính tải trang, RAG corpus nhỏ p95 <500 ms, báo cold/warm, n, corpus và concurrency. Không dùng LLM chấm LLM. Setup dùng 0 lượt provider và 0 VND phí AI. Hiệu năng nhà cung cấp chưa đo.
