"""Generalized Multi-Step Dependency Graph Planner & Reusable Aggregation Service (Phases 4, 5, 7).

Guarantees:
1. Strict Media & Upload Semantics (Phase 4):
   - Separates assigned_operator, authorized_uploader, actual_uploader/dataset_submitter,
     media_file_creator, mobile_upload, web_upload, dataset_count, video_count, image_count.
   - Never asserts operatorDisplayName == authorized_uploader without verified BE rule.
   - Never infers MOBILE channel from deviceId; marks channel-filtered queries PARTIAL when
     sourceChannel is absent.
2. Pagination & Coverage Correctness (Phase 5):
   - Inspects totalCount, hasMore, nextCursor on every page.
   - Never treats len(items) on page 1 as project total when nextCursor/hasMore indicates more pages.
   - Deduplicates task IDs, dataset IDs, and file IDs; tracks reused media across datasets.
   - Distinguishes COMPLETE_ZERO_RECORDS, COMPLETE_VERIFIED, PARTIAL_PAGINATED, PARTIAL_BUDGET_CAPPED,
     PARTIAL_FAILED_REQUESTS, BLOCKED_UNAUTHORIZED, UNKNOWN_NO_DATA.
3. Generalized Dependency Graph (Phase 7):
   - Declarative EntityDependencyEdge graph spanning projects, members, survey plans/tasks,
     drone missions, datasets, media files, defects, repair packages/items, reports, timeline.
"""

from __future__ import annotations

import re
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Literal

from tommy.contracts.common import Role
from tommy.intelligence.entity_graph import EntityKind
from tommy.intelligence.goal_engine import GoalPlan
from tommy.tools.live_be_client import LiveBEError, LiveRoadGuardGateway
from tommy.tools.semantic_tool_catalog import (
    FullToolCatalog,
    MAX_DYNAMIC_TOOL_CALLS_PER_TURN,
)

_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")

CoverageState = Literal[
    "COMPLETE_ZERO_RECORDS",
    "COMPLETE_VERIFIED",
    "PARTIAL_PAGINATED",
    "PARTIAL_BUDGET_CAPPED",
    "PARTIAL_FAILED_REQUESTS",
    "BLOCKED_UNAUTHORIZED",
    "UNKNOWN_NO_DATA",
]


@dataclass(frozen=True, slots=True)
class EntityDependencyEdge:
    """Declarative typed dependency edge for generalized multi-module planning (Phase 7)."""

    from_entity: EntityKind
    to_entity: EntityKind
    tool_id: str
    required_param: str | None
    id_field_in_parent: str | None = None
    description_vi: str = ""


ROADGUARD_DEPENDENCY_EDGES: tuple[EntityDependencyEdge, ...] = (
    EntityDependencyEdge("project", "report_summary", "summary", "projectId", None, "Báo cáo tổng hợp dự án"),
    EntityDependencyEdge("project", "timeline", "timeline", "projectId", None, "Nhật ký sự kiện dự án"),
    EntityDependencyEdge("report_summary", "timeline", "timeline", "projectId", None, "Đối chiếu nhật ký sự kiện dự án"),
    EntityDependencyEdge("project", "defect", "defects", "projectId", None, "Danh sách lỗi mặt đường"),
    EntityDependencyEdge("defect", "defect", "defect", "d", "defectId", "Chi tiết lỗi mặt đường"),
    EntityDependencyEdge("project", "project_member", "get_projects_by_projectid_members", "projectId", None, "Thành viên dự án"),
    EntityDependencyEdge("project_member", "survey_task", "get_projects_by_projectid_survey_tasks", "projectId", None, "Phân công nhiệm vụ khảo sát"),
    EntityDependencyEdge("project", "survey_plan", "get_projects_by_projectid_survey_plans", "projectId", None, "Kế hoạch khảo sát"),
    EntityDependencyEdge("project", "survey_task", "get_projects_by_projectid_survey_tasks", "projectId", None, "Nhiệm vụ bay khảo sát"),
    EntityDependencyEdge("project", "drone_mission", "get_projects_by_projectid_drone_missions", "projectId", None, "Chuyến bay Drone"),
    EntityDependencyEdge("project", "repair_package", "get_projects_by_projectid_repair_packages", "projectId", None, "Gói sửa chữa"),
    EntityDependencyEdge("project", "repair_item", "get_projects_by_projectid_crew_tasks", "projectId", None, "Nhiệm vụ đội thi công"),
    EntityDependencyEdge("project", "acceptance", "get_projects_by_projectid_repair_packages_submissions", "projectId", None, "Hồ sơ trình duyệt & nghiệm thu"),
    EntityDependencyEdge("survey_task", "dataset", "get_survey_tasks_by_taskid_datasets", "taskId", "id", "Danh sách dataset theo nhiệm vụ"),
    EntityDependencyEdge("dataset", "media_file", "get_datasets_by_id", "id", "id", "Chi tiết dataset & metadata tệp media"),
    EntityDependencyEdge("repair_package", "repair_item", "get_projects_by_projectid_repair_packages_by_packageid_items", "packageId", "id", "Hạng mục trong gói sửa chữa"),
)


@dataclass
class GenericChainExecution:
    planned_edges: list[str] = field(default_factory=list)
    executed_tools: list[str] = field(default_factory=list)
    payloads_by_tool: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    blocked_steps: list[dict[str, str]] = field(default_factory=list)
    be_calls: int = 0
    cache_hits: int = 0
    budget_capped: bool = False
    had_failures: bool = False
    citations: list[dict[str, str]] = field(default_factory=list)
    limitations: list[str] = field(default_factory=list)


class GenericDependencyPlanner:
    """Plans AND executes typed multi-step dependency chains across all RoadGuard modules."""

    def __init__(self, edges: tuple[EntityDependencyEdge, ...] = ROADGUARD_DEPENDENCY_EDGES) -> None:
        self._edges = edges

    def plan_path(
        self,
        start_entity: EntityKind,
        target_entity: EntityKind,
        *,
        max_depth: int = MAX_DYNAMIC_TOOL_CALLS_PER_TURN,
    ) -> tuple[EntityDependencyEdge, ...]:
        if start_entity == target_entity:
            # Support self-refinement edge like defect -> defect detail
            for edge in self._edges:
                if edge.from_entity == start_entity and edge.to_entity == target_entity:
                    return (edge,)
            return ()
        queue: deque[tuple[EntityKind, tuple[EntityDependencyEdge, ...]]] = deque([(start_entity, ())])
        visited: set[EntityKind] = {start_entity}
        while queue:
            curr, path = queue.popleft()
            if len(path) >= max_depth:
                continue
            for edge in self._edges:
                if edge.from_entity != curr or edge.from_entity == edge.to_entity:
                    continue
                next_path = (*path, edge)
                if edge.to_entity == target_entity:
                    return next_path
                if edge.to_entity not in visited:
                    visited.add(edge.to_entity)
                    queue.append((edge.to_entity, next_path))
        return ()

    async def execute_edges(
        self,
        edges: tuple[EntityDependencyEdge, ...],
        *,
        opaque_token: str,
        project_id: str,
        catalog: FullToolCatalog,
        gateway: LiveRoadGuardGateway,
        role: Role,
        max_calls: int = MAX_DYNAMIC_TOOL_CALLS_PER_TURN,
    ) -> GenericChainExecution:
        """Execute any planned tuple of EntityDependencyEdge dynamically using parent outputs as child inputs."""
        out = GenericChainExecution(planned_edges=[e.tool_id for e in edges])
        budget_left = max(1, min(max_calls, MAX_DYNAMIC_TOOL_CALLS_PER_TURN))
        parent_records: list[dict[str, Any]] = [{"projectId": project_id}]

        for edge_idx, edge in enumerate(edges):
            remaining_edges = len(edges) - edge_idx - 1
            resolved_params = {edge.required_param} if edge.required_param and edge.required_param != "projectId" else set()
            ok, reason = catalog.can_execute(
                edge.tool_id,
                role=role,
                has_project=True,
                resolved_params=resolved_params or None,
            )
            if not ok:
                out.blocked_steps.append({"step": edge.to_entity, "tool_id": edge.tool_id, "reason": reason})
                out.limitations.append(f"blocked:{edge.tool_id}:{reason}")
                break

            spec = catalog.get(edge.tool_id)
            assert spec is not None

            # Extract unique child IDs from previous step's records if this edge needs a non-project ID
            target_ids: list[str | None] = [None]
            if edge.required_param and edge.required_param != "projectId":
                id_key = edge.id_field_in_parent or "id"
                seen_ids: set[str] = set()
                extracted: list[str | None] = []
                for rec in parent_records:
                    val = rec.get(id_key) or rec.get("id")
                    if val is not None:
                        sval = str(val).strip()
                        if sval and _SAFE_ID_RE.fullmatch(sval) and sval not in seen_ids:
                            seen_ids.add(sval)
                            extracted.append(sval)
                target_ids = extracted
                if not target_ids:
                    break

            next_parent_records: list[dict[str, Any]] = []
            step_payloads: list[dict[str, Any]] = []

            for cid in target_ids:
                if budget_left <= 0:
                    out.budget_capped = True
                    out.limitations.append(f"call_budget_reached:{edge.tool_id}")
                    break
                try:
                    if spec.live_operation:
                        data, hit = await gateway.call_get(
                            opaque_token,
                            spec.live_operation,
                            defect_id=cid if spec.live_operation in {"defect", "eligibility"} else None,
                        )
                    else:
                        rel_path = spec.rel_path
                        if cid is not None and edge.required_param:
                            rel_path = rel_path.replace("{" + edge.required_param + "}", cid)
                        data, hit = await gateway.call_catalog_get(
                            opaque_token,
                            rel_path,
                            requires_project_scope=spec.requires_project_scope,
                            project_id=project_id if spec.requires_project_scope else None,
                        )
                    if edge.tool_id not in out.executed_tools:
                        out.executed_tools.append(edge.tool_id)
                    out.be_calls += 0 if hit else 1
                    out.cache_hits += 1 if hit else 0
                    if not hit:
                        budget_left -= 1
                    step_payloads.append(data)
                    out.citations.append({"source": f"RoadGuard GET {spec.rel_path}", "title": edge.description_vi})
                    items = data.get("items")
                    if isinstance(items, list):
                        next_parent_records.extend(r for r in items if isinstance(r, dict))
                    else:
                        next_parent_records.append(data)
                    # Reserve budget for downstream dependent edges when we already have child records
                    if remaining_edges > 0 and next_parent_records and budget_left <= remaining_edges:
                        if len(step_payloads) < len(target_ids):
                            out.budget_capped = True
                        break
                except LiveBEError as exc:
                    out.had_failures = True
                    out.blocked_steps.append({"step": f"{edge.to_entity}:{cid or project_id}", "tool_id": edge.tool_id, "reason": f"be_error:{exc.code}"})
                    out.limitations.append(f"be_error:{edge.tool_id}:{exc.code}")

            out.payloads_by_tool[edge.tool_id] = step_payloads
            parent_records = next_parent_records
            if not step_payloads:
                break

        return out


@dataclass(frozen=True, slots=True)
class SurveyUploadAuthoritySummary:
    """Strictly separates assigned_operator from authorized_uploader (Phase 4)."""

    tasks_inspected: int
    total_tasks: int | None  # None when paginated / unknown total
    has_more_tasks: bool
    assigned_operators: tuple[dict[str, Any], ...]
    authorized_uploader_verified: bool  # False unless BE policy explicitly verified
    total_datasets_reported: int | None


@dataclass(frozen=True, slots=True)
class MediaAggregationSummary:
    """Strict 10-concept media & upload aggregation with exact pagination/dedup coverage (Phases 4 & 5)."""

    tasks_inspected: int
    total_tasks: int | None
    has_more_tasks: bool
    datasets_inspected: int
    total_datasets_reported: int | None
    has_more_datasets: bool
    video_count: int
    image_count: int
    other_file_count: int
    duplicate_ids_skipped: int
    reused_media_files_across_datasets: int
    dataset_submitters: tuple[str, ...]
    media_file_creators_known: bool  # DatasetSourceFileDto has no creator field
    datasets_with_device_id: int  # Never equated to MOBILE channel
    mobile_upload_count: int | None  # None because sourceChannel is absent in OpenAPI
    web_upload_count: int | None
    coverage_state: CoverageState
    coverage_complete: bool


@dataclass
class MultiStepExecutionResult:
    executed_tools: list[str] = field(default_factory=list)
    planned_edges: list[str] = field(default_factory=list)
    blocked_steps: list[dict[str, str]] = field(default_factory=list)
    be_calls: int = 0
    cache_hits: int = 0
    authority_summary: SurveyUploadAuthoritySummary | None = None
    media_summary: MediaAggregationSummary | None = None
    citations: list[dict[str, str]] = field(default_factory=list)
    limitations: list[str] = field(default_factory=list)


def _page_has_more(payload: dict[str, Any]) -> bool:
    if payload.get("hasMore") is True:
        return True
    nc = payload.get("nextCursor")
    return isinstance(nc, str) and bool(nc.strip())


def _page_total_count(payload: dict[str, Any], item_count: int, has_more: bool) -> int | None:
    tc = payload.get("totalCount")
    if isinstance(tc, int) and not isinstance(tc, bool) and tc >= 0:
        return tc
    if has_more:
        return None  # Unknown total when paginated without totalCount!
    return item_count


class ReusableAggregationService:
    """Deterministic business aggregator over verified RoadGuard OpenAPI DTOs."""

    @staticmethod
    def aggregate_upload_authority(survey_tasks_payload: dict[str, Any]) -> SurveyUploadAuthoritySummary:
        raw_items = survey_tasks_payload.get("items")
        items = [r for r in raw_items if isinstance(r, dict)] if isinstance(raw_items, list) else []
        has_more = _page_has_more(survey_tasks_payload)
        total_tasks = _page_total_count(survey_tasks_payload, len(items), has_more)

        seen_tasks: set[str] = set()
        by_op: dict[str, dict[str, Any]] = {}
        total_datasets = 0
        all_have_ds_count = True
        for task in items:
            tid = str(task.get("id") or "").strip()
            if tid and tid in seen_tasks:
                continue
            if tid:
                seen_tasks.add(tid)
            ds_cnt = task.get("datasetCount")
            if isinstance(ds_cnt, int) and not isinstance(ds_cnt, bool) and ds_cnt >= 0:
                total_datasets += ds_cnt
            else:
                all_have_ds_count = False
            op_id = str(task.get("operatorId") or "").strip()
            op_name = str(task.get("operatorDisplayName") or op_id or "Chưa gán phi công").strip()
            key = op_id or op_name
            entry = by_op.setdefault(
                key,
                {
                    "operatorId": op_id or None,
                    "displayName": op_name,
                    "taskCount": 0,
                    "datasetCount": 0,
                    "statuses": [],
                },
            )
            entry["taskCount"] += 1
            if isinstance(ds_cnt, int) and not isinstance(ds_cnt, bool) and ds_cnt >= 0:
                entry["datasetCount"] += ds_cnt
            st = str(task.get("status") or "").strip()
            if st and st not in entry["statuses"]:
                entry["statuses"].append(st)

        return SurveyUploadAuthoritySummary(
            tasks_inspected=len(seen_tasks) if seen_tasks else len(items),
            total_tasks=total_tasks,
            has_more_tasks=has_more,
            assigned_operators=tuple(by_op.values()),
            authorized_uploader_verified=False,  # Must not assume assigned operator == authorized uploader without BE rule
            total_datasets_reported=(total_datasets if (not has_more and all_have_ds_count) else None),
        )

    @staticmethod
    def aggregate_media_from_datasets(
        survey_tasks_payload: dict[str, Any],
        task_datasets_list: list[dict[str, Any]],
        dataset_details: list[dict[str, Any]],
        *,
        had_failed_requests: bool = False,
        budget_capped: bool = False,
    ) -> MediaAggregationSummary:
        raw_tasks = survey_tasks_payload.get("items")
        tasks = [r for r in raw_tasks if isinstance(r, dict)] if isinstance(raw_tasks, list) else []
        has_more_tasks = _page_has_more(survey_tasks_payload)
        total_tasks = _page_total_count(survey_tasks_payload, len(tasks), has_more_tasks)

        has_more_datasets = any(_page_has_more(td) for td in task_datasets_list)
        duplicate_ids_skipped = 0

        # Deduplicate dataset IDs across pages
        discovered_ds_ids: set[str] = set()
        for td in task_datasets_list:
            ds_items = td.get("items")
            if isinstance(ds_items, list):
                for ds in ds_items:
                    if isinstance(ds, dict) and ds.get("id"):
                        dsid = str(ds["id"])
                        if dsid in discovered_ds_ids:
                            duplicate_ids_skipped += 1
                        else:
                            discovered_ds_ids.add(dsid)

        reported_ds_sum = sum(
            int(t["datasetCount"]) for t in tasks if isinstance(t.get("datasetCount"), int) and not isinstance(t.get("datasetCount"), bool) and t["datasetCount"] >= 0
        )
        total_ds: int | None
        if has_more_tasks or has_more_datasets:
            total_ds = None
        else:
            total_ds = max(reported_ds_sum, len(discovered_ds_ids))

        file_to_datasets: dict[str, set[str]] = {}
        seen_files: set[str] = set()
        video_count = 0
        image_count = 0
        other_count = 0
        submitters: list[str] = []
        with_device_id = 0

        for det in dataset_details:
            if not isinstance(det, dict):
                continue
            ds_id = str(det.get("id") or "unknown")
            sub_by = str(det.get("submittedBy") or "").strip()
            if sub_by and sub_by not in submitters:
                submitters.append(sub_by)
            if str(det.get("deviceId") or "").strip():
                with_device_id += 1
            src_files = det.get("sourceFiles")
            if isinstance(src_files, list):
                for sf in src_files:
                    if not isinstance(sf, dict):
                        continue
                    fid = str(sf.get("fileId") or "")
                    if fid:
                        file_to_datasets.setdefault(fid, set()).add(ds_id)
                        if fid in seen_files:
                            duplicate_ids_skipped += 1
                            continue
                        seen_files.add(fid)
                    mt = str(sf.get("mediaType") or "").lower()
                    if mt.startswith("video/"):
                        video_count += 1
                    elif mt.startswith("image/"):
                        image_count += 1
                    else:
                        other_count += 1
            pairs = det.get("pairs")
            if isinstance(pairs, list):
                for pr in pairs:
                    if not isinstance(pr, dict):
                        continue
                    vfid = str(pr.get("videoFileId") or "")
                    if vfid:
                        file_to_datasets.setdefault(vfid, set()).add(ds_id)
                        if vfid not in seen_files:
                            seen_files.add(vfid)
                            video_count += 1

        reused_across_datasets = sum(1 for ds_set in file_to_datasets.values() if len(ds_set) > 1)
        tasks_inspected = len(task_datasets_list)
        datasets_inspected = len(dataset_details)

        if had_failed_requests:
            cov_state: CoverageState = "PARTIAL_FAILED_REQUESTS"
            cov_complete = False
        elif has_more_tasks or has_more_datasets:
            cov_state = "PARTIAL_PAGINATED"
            cov_complete = False
        elif total_tasks == 0 and not has_more_tasks:
            cov_state = "COMPLETE_ZERO_RECORDS"
            cov_complete = True
        elif budget_capped or (total_tasks is not None and tasks_inspected < total_tasks) or (total_ds is not None and datasets_inspected < total_ds):
            cov_state = "PARTIAL_BUDGET_CAPPED"
            cov_complete = False
        else:
            cov_state = "COMPLETE_VERIFIED"
            cov_complete = True

        return MediaAggregationSummary(
            tasks_inspected=tasks_inspected,
            total_tasks=total_tasks,
            has_more_tasks=has_more_tasks,
            datasets_inspected=datasets_inspected,
            total_datasets_reported=total_ds,
            has_more_datasets=has_more_datasets,
            video_count=video_count,
            image_count=image_count,
            other_file_count=other_count,
            duplicate_ids_skipped=duplicate_ids_skipped,
            reused_media_files_across_datasets=reused_across_datasets,
            dataset_submitters=tuple(submitters),
            media_file_creators_known=False,
            datasets_with_device_id=with_device_id,
            mobile_upload_count=None,
            web_upload_count=None,
            coverage_state=cov_state,
            coverage_complete=cov_complete,
        )


async def execute_survey_media_dependency_plan(
    *,
    opaque_token: str,
    goal_plan: GoalPlan,
    catalog: FullToolCatalog,
    gateway: LiveRoadGuardGateway,
    role: Role,
    max_calls: int = MAX_DYNAMIC_TOOL_CALLS_PER_TURN,
) -> MultiStepExecutionResult:
    """Execute survey/media dependency graph by delegating directly to GenericDependencyPlanner.execute_edges."""
    res = MultiStepExecutionResult()
    target_pid = goal_plan.resolved_project_id
    if not target_pid:
        res.limitations.append("project_scope_required")
        return res

    planner = GenericDependencyPlanner()
    needs_authority = any(sg.target_entity == "upload_authority" for sg in goal_plan.subgoals)
    needs_media = any(sg.target_entity in {"media_file", "dataset"} for sg in goal_plan.subgoals)
    path_edges = planner.plan_path("project", "media_file" if needs_media else "survey_task")

    chain = await planner.execute_edges(
        path_edges,
        opaque_token=opaque_token,
        project_id=target_pid,
        catalog=catalog,
        gateway=gateway,
        role=role,
        max_calls=max_calls,
    )
    res.planned_edges = chain.planned_edges
    res.executed_tools = chain.executed_tools
    res.blocked_steps = chain.blocked_steps
    res.be_calls = chain.be_calls
    res.cache_hits = chain.cache_hits
    res.citations = chain.citations
    res.limitations = chain.limitations

    tasks_pages = chain.payloads_by_tool.get("get_projects_by_projectid_survey_tasks") or []
    if not tasks_pages:
        return res
    tasks_data = tasks_pages[0]

    if needs_authority or needs_media:
        res.authority_summary = ReusableAggregationService.aggregate_upload_authority(tasks_data)
        if res.authority_summary.has_more_tasks:
            res.limitations.append("paginated_tasks:unknown_total_tasks")

    if not needs_media:
        return res

    task_datasets_list = chain.payloads_by_tool.get("get_survey_tasks_by_taskid_datasets") or []
    dataset_details = chain.payloads_by_tool.get("get_datasets_by_id") or []

    res.media_summary = ReusableAggregationService.aggregate_media_from_datasets(
        tasks_data,
        task_datasets_list,
        dataset_details,
        had_failed_requests=chain.had_failures or bool(chain.blocked_steps),
        budget_capped=chain.budget_capped,
    )
    if not res.media_summary.coverage_complete:
        t_tot = str(res.media_summary.total_tasks) if res.media_summary.total_tasks is not None else "unknown"
        d_tot = str(res.media_summary.total_datasets_reported) if res.media_summary.total_datasets_reported is not None else "unknown"
        res.limitations.append(
            f"partial_coverage:{res.media_summary.coverage_state}:tasks={res.media_summary.tasks_inspected}/{t_tot},"
            f"datasets={res.media_summary.datasets_inspected}/{d_tot}"
        )
    return res
