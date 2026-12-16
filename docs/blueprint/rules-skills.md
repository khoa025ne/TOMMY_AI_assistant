# Chỉ mục Rules và Skills

Phiên bản 1.0 · nguồn Prompt 00 §G và Prompt 03. Thứ tự ưu tiên: server authorization/capability → hard policy → nghiệp vụ đã duyệt → mode/skill → style. Lane 03 viết registry chi tiết và chọn tập skill tối thiểu theo turn. Core/tools vẫn thực thi ở boundary.

| ID | Rule | Owner enforcement |
|---|---|---|
| R01 | Identity | 01 dựng actor, 03 xưng hô |
| R02 | Communication | 03 policy, 05 trải nghiệm |
| R03 | Mode | 01 schema, 03 intent, 05 selector |
| R04 | Knowledge | 02 catalog/scope, 03 citation |
| R05 | Business | 03 workflow, 04 data authority |
| R06 | Role & Permission | 01 context, 02/04 lọc, 07 session |
| R07 | Context | 01 revision, 03 clarification, 05 stale drop |
| R08 | Navigation | 04 validator, 05 click gate |
| R09 | Data Accuracy | 04 projection, 01 validate facts |
| R10 | Action | 04 allowlist, 01 finalize, 05 render |
| R11 | Confirmation | 03 intent, 04 deny mutation |
| R12 | Memory | 01 stores, 07 expiry/isolation |
| R13 | Security | 01/02/04/05 boundary, 06 assertion |
| R14 | Model Routing | 01 routing, 03 plan |
| R15 | Cost | 01 ledger, 06 gate |
| R16 | Performance | 01/02 budgets, 05 rendering |
| R17 | Error Recovery | 01 orchestration, 03 output, 05 recovery |
| R18 | Output Contract | 01 response, 04 typed evidence, 05 validator |
| R19 | Versioning | 02 index, 03 registry, 07 schema |
| R20 | Evaluation | 06 harness, 07 assembled candidates |

| ID | Skill | Kiểm tra chính |
|---|---|---|
| S01 | intent-detection | exact/negation/typo |
| S02 | context-resolution | scope đổi, đại từ mơ hồ |
| S03 | knowledge-retrieval | citation, no source |
| S04 | data-verification | evidence, freshness |
| S05 | response-composition | partial và typed output |
| S06 | pm-onboarding | PM, course scope |
| S07 | supervisor-onboarding | SUP, course scope |
| S08 | guided-navigation | action allowlist |
| S09 | mobile-workflow-explainer | OP/Crew/Reporter gián tiếp |
| S10 | project-analysis | scope dự án |
| S11 | timeline-analysis | dependency có chứng cứ |
| S12 | drone-operations | coverage/upload tách OP return |
| S13 | defect-analysis | severity/sources có căn cứ |
| S14 | repair-management | NORMAL/Fast Track tách |
| S15 | field-coordination | readback/assignment |
| S16 | approval-assistance | quyền, bước trước |
| S17 | acceptance-assistance | line evidence và điều kiện final |
| S18 | smart-navigation | exact command 0 call |
| S19 | report-generation | formula deterministic |
| S20 | task-planning | nháp, missing fields |
| S21 | gis-routing | origin/destination/mode |
| S22 | handoff-composer | plain text, không gửi |
| S23 | tool-selection | schema và allowlist |
| S24 | cost-optimization | budget cap và unknown |
| S25 | security-guard | deny scope/prompt injection |
| S26 | error-recovery | clarification/partial/cancel |
