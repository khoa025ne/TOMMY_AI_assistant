# Chiến lược kiểm thử

Phiên bản 1.0 · nguồn Prompt 00 §E–F, Prompt 06 và các [plan](../plans).

Setup kiểm strict schemas/fixtures ở Python và AJV, health/deny, explicit demo, origin/peer, no outbound và SQLite temp/WAL/FTS5. Scope test tạo repo temp và kiểm file mới, shared init, rename, committed HEAD. Green trước commit/tag; xác minh import ở checkout sạch và tất cả sibling worktree bằng SHA/status.

Lane làm RED/GREEN cho hành vi theo coverage matrix, không import implementation tương lai. 07 chạy assembled contract, integration, migrations, UI/visual và benchmark qua synthetic offline. 06 giữ report OFFLINE_CONTRACT, LIVE_MODEL, LIVE_INTEGRATION riêng; deferred là NOT_RUN. Dùng negative tests fail closed, session isolation, scope/cost/typed facts và quy trình review. ≥95% correctness với human review là mục tiêu live về sau, chưa đo. [Coverage](../plans/coverage.md) trace từng ID.
