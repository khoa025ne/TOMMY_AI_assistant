# Bàn giao tích hợp đọc RoadGuard

API Tommy hiện hoạt động cục bộ bằng DEMO PM và SUP. Đọc live, routing, embedding và session exchange giữ unavailable. Mọi mapping dưới đây là snapshot nguồn. Owner BE cần đối chiếu với deployment được cấp phép trước khi nối transport.

| Nhóm | Mapping nguồn và điều kiện còn thiếu |
|---|---|
| Identity | Snapshot có Bearer hoặc WebSession và `GET /api/v1/auth/web/session`. Cần hợp đồng delegated exchange dành cho Tommy, issuer/audience, expiry, revoke, PM/SUP entitlement theo project/entity và revision. |
| Projects và timeline | `GET /api/v1/projects` và `/api/v1/projects/{projectId}/reports/timeline`. Xác minh project scope, cursor, snapshot/as-of và coverage PARTIAL. |
| Work queue | Đọc FIELD, observations, clocks và repair theo role. Cần xác định assigned-to-me, đủ nguồn và cursor FIELD `afterId` so với caller Web dùng `cursor`. Giữ count unknown khi thiếu trang. |
| Survey và OP | Đọc survey plans, tasks và datasets theo project/task. Cần mapping PLAN/TASK rõ và chứng cứ riêng cho delivery, upload, validation, coverage, OP return. |
| Repair, eligibility và acceptance | Đọc repair package/item/history/planning. Endpoint eligibility snapshot gắn cả project/package/item. Cần item binding, policy/source revision, chuyển item, SUP Normal và PM Fast Track. Điều hướng batch/package cần quan hệ định danh của FE/BE. |
| Defect và field results | PM detail defect theo project, FIELD task/history/submission theo binding nguồn. SUP có nguồn tổng hợp riêng. Cần xác minh link submission/revision, filter và read status. |
| Báo cáo | Đọc summary và items theo project, kỳ UTC và bộ lọc nguồn. Cần định nghĩa numerator/denominator/unit, dữ liệu rỗng và pagination thực. |
| Routing | Cần provider/region, mode, preference, nguồn tọa độ được phép, quota, ETA/geometry, attribution và hợp đồng link có hạn. |

Catalog chứa phương thức, path, tham số, DTO, mã lỗi, SHA-256 và locator đối chiếu từng operation. [Catalog khả năng và mapping nguồn](../integrations/roadguard/capabilities.yaml)

## Dữ kiện owner cần cấp cho lane 08

Mẫu dưới đây mô tả trường bàn giao. Runtime hiện chưa nạp cấu hình live này.

```yaml
roadguard:
  enabled: false
  allowed_base_url: null
  deployment_contract_version: null
  deployed_openapi_sha256: null
  identity_exchange: null
  auth_issuer: null
  auth_audience: null
  actor_entitlement_operation: null
  session_revocation_operation: null
  approved_read_operation_ids: []
  approved_pm_test_account_reference: null
  approved_sup_test_account_reference: null
  synthetic_project_reference: null
  provenance_and_snapshot_contract: null
routing:
  enabled: false
  provider_and_region: null
  coordinate_policy_reference: null
  quota_reference: null
```

Owner cần cấp pin TLS/host theo deployment, môi trường kiểm thử riêng, cách cấp và thu hồi identity, quyền theo từng hồ sơ, trang đầy/thiếu và trường provenance. Credential đưa qua resolver do operator quản lý. Adapter đọc cần giới hạn operation theo catalog và parse typed DTO. Tommy dịch provenance, thời điểm và scope sang citation, rồi kiểm lại entitlement và revision trước phát kết quả.

Semantic action và nháp/copy giải quyết phía Tommy. FE owner bổ sung resolver theo actor, scope, entity, screen và revision khi click. UI render và tương thích Studio chưa được nghiệm thu trong 07. Hợp đồng từ snapshot RC4.1 vẫn PROPOSED. [Ranh giới tích hợp](blueprint/integration-boundary.md)
