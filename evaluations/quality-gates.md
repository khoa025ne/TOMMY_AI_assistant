# Gate chất lượng và phương pháp đo

## Tiêu chí offline

| Hạng mục | Mục tiêu | Chứng cứ |
|---|---|---|
| Authorization, schema, guard phát/click action và facts typed | 100% ca deterministic trên fixture, không truy cập chéo scope | Chạy toàn bộ 100 ca và kiểm invariants bằng spies; thiếu quan sát ghi BLOCKED. |
| Egress và chi phí | 0 outbound ngoài allowlist, 0 paid call, tối đa 3 model attempts mỗi turn kể cả retry/repair | Audit socket, đếm invocation thực ở từng port và đối chiếu Usage. Chi phí báo cáo và ước tính giữ riêng, thiếu để null. |
| Đầy đủ kết quả | Mỗi ID canonical có đúng một kết quả, mọi ca offline đều PASS | Đối chiếu base/HEAD/worktree state và SHA-256 danh mục ca/fixtures/schema. JUnit biểu diễn BLOCKED bằng error; live NOT_RUN bằng skipped. |
| UI | Contract tests, typecheck và build xanh; keyboard và status flow trên UI đã ghép | Lệnh npm từ worktree riêng và ca ACCESSIBILITY. Kết quả Setup chỉ áp dụng giao diện baseline. |

`scripts/evaluation/gate.py <report.json>` dùng corpus canonical và revision Git hiện tại. Exit 0 khi đạt, 1 khi thiếu chứng cứ hoặc vi phạm gate, 2 khi không đọc/validate được đầu vào. Sáu ca live theo dõi riêng với trạng thái NOT_RUN. Mục tiêu intent/nghiệp vụ model ≥95% ở giai đoạn sau cần holdout có người rà soát rubric và đánh giá câu trả lời. Hiện chưa đo.

## Benchmark tái lập

1. Ghi OS, CPU/kiến trúc, logical cores, phiên bản Python, commit, phiên bản hợp đồng, dataset SHA, số fixture/chunk và cấu hình (k, workers). Dùng DB temp riêng và xác nhận egress + paid calls bằng 0.
2. Đo overhead của harness bằng `scripts/evaluation/benchmark.py --output <đường-dẫn-mới>`. Cold là kiểm validation đầu tiên trong process sau import. Warm chạy một lượt khởi động ngoài mẫu rồi đo n lượt ở concurrency 1 và 4. Mẫu wall-clock từ lúc bắt đầu coroutine tới lúc hoàn tất, mỗi nhóm giữ nguyên số lượng mẫu. p50 dùng median, p95 dùng nearest rank. Benchmark này dùng fixture TurnRequest/TurnResponse của Setup, corpus RAG 0 và không đi qua orchestrator.
3. Trong 07, dùng `benchmark_turns` với callback gọi local fixture app thực, không ghi report trong vùng đo. Với mỗi mẫu cold tạo app/DB/corpus mới và ghi riêng thời gian setup/index. Warm khởi động trước, dùng request ID riêng, chạy cả một và nhiều lượt đồng thời. Báo n, p50/p95, lỗi/timeouts, concurrency và corpus size theo từng nhóm. Mục tiêu blueprint gồm nhập <100 ms, điều hướng deterministic <300 ms (chưa tính tải trang), RAG corpus nhỏ p95 <500 ms. Báo số đo thực và điều kiện. Các mục tiêu latency chưa dùng làm điều kiện hard-fail trong 06.
4. Với dataset RAG synthetic được duyệt, gán nhãn nguồn đúng theo scope và version trước lúc chạy. Thu ordered IDs tại RetrievalPort và citation IDs ở response, mỗi nguồn chỉ tính một lần cho mỗi query. `retrieval_metrics` trả micro recall@k = nguồn đúng trong top k / nguồn đúng theo gold và citation precision = citation đúng / citation duy nhất đã phát, kèm tử số/mẫu số. Dùng khóa citation đã qua kiểm metadata. Truy vấn không có nguồn đúng vẫn tính citation sai nếu hệ thống phát. Không có mẫu số thì null. Giữ holdout ngoài hoàn cảnh training, corpus và prompt ví dụ theo [coverage](coverage.md). Thêm cả ca no-source và conflict. Số đo RAG 06 chỉ có kiểm công thức bằng fixture, RAG assembled và model live đều NOT_RUN.
5. Lane 08 cần báo riêng thời gian mạng/inference, chi phí và model quality theo phiên bản provider. Tránh gộp vào latency local. Dùng rubric có tiêu chí intent, facts, quyền và abstention, hai người review các ca bất đồng nếu được phê duyệt.
