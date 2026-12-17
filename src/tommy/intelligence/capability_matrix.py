"""Full Hoàng Hải / RoadGuard Capability Knowledge Matrix (Section 6).

Documents every operational module's business purpose, actors, permissions, entities,
relationships, workflow, state transitions, relevant APIs, required fields, available
calculations, supported/unsupported user questions, missing integrations, and provenance.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ModuleCapabilitySpec:
    module_id: str
    business_purpose: str
    actors: tuple[str, ...]
    permissions: str
    entities: tuple[str, ...]
    relationships: tuple[str, ...]
    workflow: str
    state_transitions: str
    relevant_apis: tuple[str, ...]
    required_fields: tuple[str, ...]
    available_calculations: tuple[str, ...]
    supported_questions: tuple[str, ...]
    unsupported_requirements: tuple[str, ...]
    missing_integration: tuple[str, ...]
    evidence_provenance: str


HOANG_HAI_CAPABILITY_MATRIX: tuple[ModuleCapabilitySpec, ...] = (
    ModuleCapabilitySpec(
        module_id="projects_core",
        business_purpose="Quản lý danh mục dự án bảo hành đường bộ, phạm vi và vòng đời dự án.",
        actors=("PM", "SUP"),
        permissions="PM/SUP chỉ đọc các dự án nằm trong permitted_projects của phiên JWT.",
        entities=("Project", "ProjectOverview"),
        relationships=("Project -> Members", "Project -> RoadSections", "Project -> SurveyPlans", "Project -> Defects", "Project -> RepairPackages"),
        workflow="Chọn dự án -> theo dõi chỉ số tổng quan -> điều hướng sang các phân hệ nghiệp vụ.",
        state_transitions="ACTIVE -> COMPLETED / ARCHIVED",
        relevant_apis=("GET /projects", "GET /projects/overviews", "GET /projects/{projectId}/lifecycle"),
        required_fields=("projectId", "name"),
        available_calculations=("Đếm số dự án được phép đọc", "Khớp tên dự án theo mention tự nhiên"),
        supported_questions=("Danh sách dự án tôi được xem", "Tổng quan nhanh dự án A"),
        unsupported_requirements=("Tạo/xóa/chỉnh sửa thông tin dự án"),
        missing_integration=(),
        evidence_provenance="RoadGuard GET /projects, /projects/overviews",
    ),
    ModuleCapabilitySpec(
        module_id="members_personnel",
        business_purpose="Quản lý cơ cấu nhân sự tham gia dự án (PM, SUP, OP, CREW) và ứng viên đủ điều kiện bổ sung.",
        actors=("PM", "SUP"),
        permissions="member-contacts & task-assignees đã có role PM/SUP; /members & /members/eligible đang DISCOVERED (rỗng roles).",
        entities=("ProjectMember", "EligibleProjectMember", "User"),
        relationships=("Project -> ProjectMember", "Project -> EligibleProjectMember (ứng viên chưa tham gia)"),
        workflow="Kiểm tra nhân sự đang tham gia -> thêm thành viên từ danh sách eligible -> phân công nhiệm vụ.",
        state_transitions="ACTIVE / INACTIVE",
        relevant_apis=("GET /projects/{projectId}/members", "GET /projects/{projectId}/members/eligible", "GET /projects/{projectId}/member-contacts", "GET /projects/{projectId}/task-assignees"),
        required_fields=("userId", "displayName", "role", "status"),
        available_calculations=("Đếm thành viên theo vai trò (khi được duyệt quyền)", "Tách biệt eligible vs đã tham gia"),
        supported_questions=("Ai là thành viên dự án?", "Danh bạ liên hệ nhân sự dự án"),
        unsupported_requirements=("Thêm/gỡ thành viên khỏi dự án", "Gửi PII ra LLM ngoài"),
        missing_integration=("Xác minh [Authorize] cho GET /projects/{projectId}/members & /users"),
        evidence_provenance="RoadGuard GET /projects/{projectId}/members (LOCAL_ONLY_NO_PII_EGRESS)",
    ),
    ModuleCapabilitySpec(
        module_id="survey_drone_datasets",
        business_purpose="Lập kế hoạch bay khảo sát, giao nhiệm vụ cho Phi công Drone và tiếp nhận bộ dữ liệu khảo sát (datasets).",
        actors=("PM", "SUP", "OP"),
        permissions="drone-missions (PM), datasets/{id} (PM/SUP/OP); survey-plans, survey-tasks, survey-tasks/{taskId}/datasets đang DISCOVERED.",
        entities=("SurveyPlan", "SurveyTask", "DroneMission", "Dataset"),
        relationships=("Project -> SurveyPlan -> SurveyTask (operatorId, operatorDisplayName, datasetCount) -> Dataset (submittedBy, deviceId, sourceFiles, pairs)"),
        workflow="Tạo kế hoạch bay -> giao SurveyTask cho Operator -> Operator bay & nộp Dataset -> kiểm tra coverage.",
        state_transitions="PLANNED -> ASSIGNED -> IN_PROGRESS -> COMPLETED / POSTPONED",
        relevant_apis=("GET /projects/{projectId}/survey-plans", "GET /projects/{projectId}/survey-tasks", "GET /survey-tasks/{taskId}/datasets", "GET /datasets/{id}", "GET /datasets/{datasetId}/coverage", "GET /projects/{projectId}/drone-missions"),
        required_fields=("taskId", "operatorId", "operatorDisplayName", "datasetCount", "datasetId", "submittedBy", "deviceId", "sourceFiles"),
        available_calculations=("Tổng hợp người được phân công bay/nộp video", "Đếm số dataset và số tệp video/ảnh qua chuỗi đa bước 3 API"),
        supported_questions=("Ai đang nắm quyền nộp video?", "Dự án có bao nhiêu dataset / video / ảnh từ khảo sát?"),
        unsupported_requirements=("Tạo đợt bay hoặc gán phi công mới", "Tải nhị phân video/ảnh gốc"),
        missing_integration=("Xác minh [Authorize] cho survey-tasks & survey-tasks/{taskId}/datasets", "Thiếu trường sourceChannel (MOBILE vs WEB) rõ ràng trên DatasetDetailView", "Thiếu API tổng hợp media cấp dự án (tránh vượt trần 3 GET/lượt khi dự án nhiều task)"),
        evidence_provenance="RoadGuard Multi-Step GET survey-tasks -> datasets -> datasets/{id}",
    ),
    ModuleCapabilitySpec(
        module_id="media_uploads_evidence",
        business_purpose="Quản lý tệp ảnh/video khảo sát, chứng cứ phản ánh, chứng cứ kiểm tra hiện trường và chứng cứ sửa chữa.",
        actors=("PM", "SUP", "OP", "CREW", "REPORTER"),
        permissions="GET /files/{fileId}, /uploads/{uploadId} theo scope; không tải stream nội dung qua Tommy.",
        entities=("MediaFile", "UploadSession", "FieldSubmissionEvidence", "RepairEvidence", "CaseReportEvidence"),
        relationships=("Dataset -> DatasetSourceFileDto (mediaType)", "FieldTask -> FieldSubmission -> FieldEvidenceDeclaration", "RepairItem -> RepairEvidence"),
        workflow="Khởi tạo upload session -> tải lên -> gắn với Dataset / FieldSubmission / RepairItem.",
        state_transitions="PENDING -> COMPLETED / FAILED / CANCELLED",
        relevant_apis=("GET /datasets/{id}", "GET /files/{fileId}", "GET /uploads/{uploadId}", "GET /projects/{projectId}/crew-tasks/{taskId}/evidence/{fileId}"),
        required_fields=("fileId", "mediaType", "sizeBytes", "status"),
        available_calculations=("Phân loại video/* vs image/* trong DatasetDetailView.sourceFiles", "Khử trùng theo fileId"),
        supported_questions=("Số video và ảnh trong dataset khảo sát đã kiểm tra"),
        unsupported_requirements=("Tải/hiển thị file ảnh hoặc video trực tiếp trong chat"),
        missing_integration=("Thiếu endpoint liệt kê/đếm tổng toàn bộ upload theo projectId + sourceChannel=MOBILE"),
        evidence_provenance="RoadGuard DatasetDetailView.sourceFiles (chỉ metadata, không egress)",
    ),
    ModuleCapabilitySpec(
        module_id="ai_detection_defects",
        business_purpose="Tiếp nhận phát hiện sơ bộ từ AI, thẩm định thành hư hỏng mặt đường chính thức và theo dõi trạng thái xử lý.",
        actors=("PM", "SUP"),
        permissions="GET /defects (PM); GET /reports/summary (PM/SUP); /ai-candidates đang DISCOVERED.",
        entities=("AICandidate", "Defect"),
        relationships=("Dataset -> AICandidate (sơ bộ, chưa duyệt) -> Defect (đã xác minh) -> RepairItem"),
        workflow="AI phát hiện ứng viên -> PM thẩm định (Accept/Reject) -> tạo Defect chính thức -> theo dõi OPEN/COMPLETED.",
        state_transitions="OPEN -> IN_PROGRESS -> COMPLETED / CLOSED",
        relevant_apis=("GET /projects/{projectId}/reports/summary", "GET /projects/{projectId}/defects", "GET /projects/{projectId}/defects/{defectId}", "GET /projects/{projectId}/ai-candidates"),
        required_fields=("defectId", "status", "severity", "dueDate", "projectDistinctDefects", "defectsByStatus"),
        available_calculations=("Đếm tổng lỗi phân biệt (distinct)", "Lọc lỗi mở / đã xong", "Xếp hạng ưu tiên quá hạn"),
        supported_questions=("Dự án có bao nhiêu lỗi?", "Bỏ lỗi đã xong còn bao nhiêu?", "Hôm nay ưu tiên lỗi nào?"),
        unsupported_requirements=("Duyệt/từ chối ứng viên AI thay PM"),
        missing_integration=("Xác minh [Authorize] cho /ai-candidates & /verification-inbox"),
        evidence_provenance="RoadGuard GET /reports/summary, /defects",
    ),
    ModuleCapabilitySpec(
        module_id="repairs_acceptance",
        business_purpose="Gom lỗi thành gói sửa chữa, trình Giám sát phê duyệt, giao đội thi công, nghiệm thu từng hạng mục và ký số đóng đợt.",
        actors=("PM", "SUP", "CREW"),
        permissions="PM lập gói & giao việc; CHỈ SUP được duyệt/từ chối/nghiệm thu/ký số. Zero Money (chỉ khối lượng kỹ thuật).",
        entities=("RepairPackage", "RepairItem", "CrewTask", "Acceptance"),
        relationships=("Project -> RepairPackage -> RepairItem -> CrewTask -> Acceptance"),
        workflow="DRAFT -> PENDING_APPROVAL -> APPROVED/REVISION_REQUIRED -> ASSIGNED -> IN_PROGRESS -> PENDING_INSPECTION -> COMPLETED.",
        state_transitions="APPROVED đóng băng hồ sơ (read-only); Sign-off chỉ khi 100% hạng mục PASSED.",
        relevant_apis=("GET /projects/{projectId}/repair-packages/eligibility", "GET /projects/{projectId}/repair-packages/submissions", "GET /projects/{projectId}/crew-tasks", "GET /projects/{projectId}/reports/summary"),
        required_fields=("repairItemsByStatus", "repairAcceptanceRate", "packageId", "status"),
        available_calculations=("Tỷ lệ nghiệm thu khi mẫu số > 0", "Kiểm tra điều kiện chưa hoàn tất dự án"),
        supported_questions=("Tỷ lệ nghiệm thu bao nhiêu?", "Dự án đã xong hết chưa?", "Tiến độ sửa chữa thế nào?"),
        unsupported_requirements=("Tự duyệt gói sửa chữa", "Tính giá tiền/BOQ tài chính (Zero Money invariant)"),
        missing_integration=("Xác minh [Authorize] cho /repair-packages & /repair-packages/{packageId}/items"),
        evidence_provenance="RoadGuard GET /reports/summary, /repair-packages/submissions",
    ),
    ModuleCapabilitySpec(
        module_id="reports_timeline_governance",
        business_purpose="Cung cấp báo cáo KPI tổng hợp, phân tích rủi ro, dòng thời gian sự kiện, tim tuyến GIS và điều phối ngoại tuyến.",
        actors=("PM", "SUP"),
        permissions="PM/SUP đọc theo projectId; kiểm chứng availability (AVAILABLE vs UNAVAILABLE != 0).",
        entities=("ReportSummary", "TimelineEvent", "RoadGeometry", "OfflineSync", "Notification"),
        relationships=("Project -> ReportSummary", "Project -> TimelineEvent", "Project -> RoadGeometry"),
        workflow="Đọc chỉ số tổng hợp -> đối chiếu timeline -> rà soát rủi ro & cảnh báo.",
        state_transitions="Event append-only; timeline availability AVAILABLE/PARTIAL/UNAVAILABLE.",
        relevant_apis=("GET /projects/{projectId}/reports/summary", "GET /projects/{projectId}/reports/timeline", "GET /projects/{projectId}/road-coverage", "GET /projects/{projectId}/road-geometry-submission"),
        required_fields=("readAt", "metrics[].availability", "metrics[].value", "items[].eventType"),
        available_calculations=("Phân biệt null/UNAVAILABLE với 0", "So sánh chênh lệch tuyệt đối khi kỳ gốc = 0"),
        supported_questions=("Xem lịch sử sự kiện gần đây", "Độ phủ khảo sát hiện tại", "Phân tích tiến độ dự án"),
        unsupported_requirements=("Tự theo dõi nền sau khi đóng web", "Tự gửi email/thông báo ngoài phiên"),
        missing_integration=("Xác minh [Authorize] cho /offline/* và /notifications"),
        evidence_provenance="RoadGuard GET /reports/summary, /reports/timeline",
    ),
)


def summarize_capability_matrix() -> list[dict[str, object]]:
    return [
        {
            "module_id": m.module_id,
            "actors": list(m.actors),
            "entities": list(m.entities),
            "relevant_apis": list(m.relevant_apis),
            "missing_integration": list(m.missing_integration),
        }
        for m in HOANG_HAI_CAPABILITY_MATRIX
    ]
