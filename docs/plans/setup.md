# Setup và Master Blueprint Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans. Steps use checkbox notation for tracking.

**Goal:** Freeze hợp đồng và đưa sáu lane vào worktree độc lập từ baseline được xác minh.

**Architecture:** New repo local, FastAPI loopback deny-by-default, React mount tối thiểu, SQLite temp và shared Python/JSON Schema.

**Tech Stack:** Python 3.12, uv, FastAPI/Pydantic, Node 24, React/Vite, Git.

**Spec:** `TOMMY_CODEX_PROMPT_PACK/00-SETUP-MASTER-BLUEPRINT.md` trong ZIP.

## Global Constraints

Không chạy task 01–08. Không sửa Web/Mobile/BE, Docker, push, live request hay cài system-wide.

- [x] Audit root/Git, runtimes/disk/loopback, nguồn và xác minh RC4.1 tĩnh. Ghi provenance và gate unavailable.
- [x] RED các kiểm thử setup và schema consumer. Freeze schema/ports/HTTP rồi GREEN. Review security, boundary và copy demo.
- [x] Hoàn thành blueprint, rules/skills, ownership với checker và plan 01–08 có test cụ thể.
- [x] Chạy locked/offline tests, lint, type, schema và UI build. Ghi lệnh và kết quả vào [bàn giao](../handoffs/setup.md).
- Gate chốt commit: chạy trên staged checkout sạch. Sau commit mới gắn tag baseline và thêm sáu sibling worktree. Xác minh root/HEAD/branch/status và scope. Ghi SHA trong báo cáo bàn giao bên ngoài commit.
