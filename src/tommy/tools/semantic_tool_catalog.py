"""Full Semantic Tool Catalog (125 candidate GETs), E5 Semantic Tool Retrieval & Bounded Multi-Step Executor.

Governance invariants:
- Strictly read-only (method == "GET"). Zero write/SQL/shell/admin capabilities.
- Clear lifecycle separation: DISCOVERED, VERIFIED, APPROVED, ENABLED, LIVE_TESTED.
- Only tools with enabled=True (currently the 8 leader-approved GETs) may execute against BE.
- All unverified or unapproved tools remain disabled=True (fail-closed) even if retrieved by semantic search.
- Never sends PII, crew rosters, GPS coordinates, or raw BE JSON to external LLMs.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import numpy as np
from pydantic import Field

from tommy.contracts.common import Role, WireModel
from tommy.intelligence.lowtech_assistant import friendly_tool_label
from tommy.intelligence.semantic_metrics import fold_vi
from tommy.tools.live_be_client import LiveBEError, LiveRoadGuardGateway

LifecycleStatus = Literal["DISCOVERED", "VERIFIED", "APPROVED", "ENABLED", "LIVE_TESTED"]
DEFAULT_CATALOG_PATH = Path(__file__).resolve().parent / "full_tool_catalog.json"
MAX_DYNAMIC_TOOL_CALLS_PER_TURN = 3


class CatalogToolSpec(WireModel):
    tool_id: str
    live_operation: str | None = None
    method: Literal["GET"] = "GET"
    path: str
    rel_path: str
    canonical_path: str
    module: str
    batch_group: str
    domains: tuple[str, ...] = ()
    summary: str = ""
    semantic_description: str
    parameters: tuple[str, ...] = ()
    roles: tuple[str, ...] = ()
    role_source: str = "UNSPECIFIED_IN_OPENAPI"
    requires_project_scope: bool = True
    supports_pagination: bool = False
    sensitive_fields: tuple[str, ...] = ()
    egress_policy: str = "LOCAL_ONLY_DEFAULT"
    lifecycle_status: LifecycleStatus = "DISCOVERED"
    enabled: bool = False
    empty_roles_approved: bool = False
    source_origin: str = "openapi.json"

    def role_allowed(self, role: Role) -> bool:
        if not self.roles:
            # Fail-closed when roles are empty unless explicitly approved by policy.
            return bool(self.empty_roles_approved and self.enabled and role in {Role.PM, Role.SUP})
        target = role.value.upper()
        allowed_set = {r.upper() for r in self.roles}
        if target == "SUP":
            return "SUP" in allowed_set or "SUPERVISOR" in allowed_set
        return target in allowed_set

    def has_unresolved_entity_param(self, resolved_params: set[str] | None = None) -> bool:
        stripped = self.rel_path.replace("{projectId}", "").replace("{p}", "")
        for p in (resolved_params or set()):
            stripped = stripped.replace("{" + p + "}", "")
        return "{" in stripped or "}" in stripped


class ToolDiscoveryHit(WireModel):
    tool_id: str
    rel_path: str
    module: str
    batch_group: str
    lifecycle_status: LifecycleStatus
    enabled: bool
    role_allowed: bool
    score: float = Field(ge=-1.0, le=2.0)
    egress_policy: str
    summary: str


@dataclass(frozen=True, slots=True)
class ToolDiscoveryResult:
    executable: tuple[ToolDiscoveryHit, ...]
    blocked_candidates: tuple[ToolDiscoveryHit, ...]
    all_top_hits: tuple[ToolDiscoveryHit, ...]


class FullToolCatalog:
    """In-memory validated registry of all 125 candidate RoadGuard GET operations."""

    def __init__(
        self,
        tools: tuple[CatalogToolSpec, ...],
        *,
        be_sha: str = "9cfadaa06",
        header_lifecycle_counts: dict[str, int] | None = None,
        header_total_gets: int | None = None,
    ) -> None:
        self.tools = tools
        self.be_sha = be_sha
        self._by_id: dict[str, CatalogToolSpec] = {t.tool_id: t for t in tools}
        self._header_lifecycle_counts = dict(header_lifecycle_counts) if header_lifecycle_counts is not None else None
        self._header_total_gets = header_total_gets

    @classmethod
    def load(cls, path: Path = DEFAULT_CATALOG_PATH) -> FullToolCatalog:
        raw = json.loads(path.read_text(encoding="utf-8"))
        specs = tuple(CatalogToolSpec.model_validate(item) for item in raw.get("tools", []))
        raw_lc = raw.get("lifecycle_counts")
        header_lc = {str(k): int(v) for k, v in raw_lc.items()} if isinstance(raw_lc, dict) else None
        raw_total = raw.get("total_candidate_gets")
        header_total = int(raw_total) if isinstance(raw_total, int) else None
        return cls(
            specs,
            be_sha=str(raw.get("be_sha_reference") or "9cfadaa06"),
            header_lifecycle_counts=header_lc,
            header_total_gets=header_total,
        )

    def get(self, tool_id: str) -> CatalogToolSpec | None:
        return self._by_id.get(tool_id)

    def enabled_tools(self) -> tuple[CatalogToolSpec, ...]:
        return tuple(t for t in self.tools if t.enabled and t.lifecycle_status in {"ENABLED", "LIVE_TESTED"})

    def can_execute(
        self,
        tool_id: str,
        *,
        role: Role,
        has_project: bool,
        resolved_params: set[str] | None = None,
    ) -> tuple[bool, str]:
        spec = self._by_id.get(tool_id)
        if spec is None:
            return False, "unknown_tool"
        if not spec.enabled or spec.lifecycle_status not in {"ENABLED", "LIVE_TESTED"}:
            return False, f"tool_disabled:{spec.lifecycle_status}"
        if not spec.live_operation and spec.has_unresolved_entity_param(resolved_params):
            return False, "entity_id_required"
        if not spec.roles and not spec.empty_roles_approved:
            return False, "role_unverified_empty"
        if not spec.role_allowed(role):
            return False, f"role_forbidden:{role.value}"
        if spec.requires_project_scope and not has_project:
            return False, "project_scope_required"
        return True, "allowed"

    def integrity_report(self) -> dict[str, Any]:
        """Compare header metadata against actual tool rows and report any discrepancies (S10)."""
        actual_lc: dict[str, int] = {}
        for t in self.tools:
            actual_lc[t.lifecycle_status] = actual_lc.get(t.lifecycle_status, 0) + 1
        discrepancies: list[str] = []
        if self._header_total_gets is not None and self._header_total_gets != len(self.tools):
            discrepancies.append(
                f"total_candidate_gets header={self._header_total_gets} actual={len(self.tools)}"
            )
        if self._header_lifecycle_counts is not None and self._header_lifecycle_counts != actual_lc:
            discrepancies.append(
                f"lifecycle_counts header={self._header_lifecycle_counts} actual={actual_lc}"
            )
        empty_roles = [t.tool_id for t in self.tools if not t.roles and not t.empty_roles_approved]
        return {
            "metadata_consistent": len(discrepancies) == 0,
            "discrepancies": discrepancies,
            "header_lifecycle_counts": self._header_lifecycle_counts,
            "actual_lifecycle_counts": actual_lc,
            "empty_roles_blocked_count": len(empty_roles),
            "empty_roles_blocked_sample": empty_roles[:10],
        }

    def stats(self) -> dict[str, Any]:
        by_lifecycle: dict[str, int] = {}
        by_batch: dict[str, int] = {}
        for t in self.tools:
            by_lifecycle[t.lifecycle_status] = by_lifecycle.get(t.lifecycle_status, 0) + 1
            by_batch[t.batch_group] = by_batch.get(t.batch_group, 0) + 1
        return {
            "be_sha_reference": self.be_sha,
            "total_candidate_gets": len(self.tools),
            "enabled_count": len(self.enabled_tools()),
            "disabled_count": len(self.tools) - len(self.enabled_tools()),
            "lifecycle_counts": by_lifecycle,
            "batch_counts": by_batch,
        }


class SemanticToolRetriever:
    """Zero-hardcode semantic discovery over all 125 BE GET tools using local ONNX E5 + lexical tie-break."""

    def __init__(self, catalog: FullToolCatalog, embedding: Any | None = None) -> None:
        self.catalog = catalog
        self._embedding = embedding
        self._matrix: np.ndarray[Any, Any] | None = None
        self._folded_docs: tuple[set[str], ...] = tuple(
            set(fold_vi(t.semantic_description).split()) for t in catalog.tools
        )

    async def _ensure_matrix(self) -> np.ndarray[Any, Any] | None:
        if self._embedding is None:
            return None
        if self._matrix is not None:
            return self._matrix
        texts = [t.semantic_description for t in self.catalog.tools]
        all_vecs: list[tuple[float, ...]] = []
        chunk_size = 32
        for i in range(0, len(texts), chunk_size):
            batch = await self._embedding.embed_passages(texts[i : i + chunk_size])
            if batch.status != "ok" or len(batch.vectors) != len(texts[i : i + chunk_size]):
                return None
            all_vecs.extend(batch.vectors)
        self._matrix = np.asarray(all_vecs, dtype=np.float64)
        return self._matrix

    async def discover(
        self,
        query: str,
        *,
        role: Role,
        has_project: bool,
        top_k: int = 5,
    ) -> ToolDiscoveryResult:
        q_tokens = set(fold_vi(query).split())
        matrix = await self._ensure_matrix()
        sem_scores: np.ndarray[Any, Any] | None = None
        if matrix is not None and self._embedding is not None:
            norm_q = fold_vi(query)
            probe = f"{query.strip()} ({norm_q})" if norm_q else query.strip()
            q_batch = await self._embedding.embed([probe])
            if q_batch.status == "ok" and q_batch.vectors:
                sem_scores = matrix @ np.asarray(q_batch.vectors[0], dtype=np.float64)

        ranked: list[tuple[float, CatalogToolSpec]] = []
        for idx, spec in enumerate(self.catalog.tools):
            doc_tokens = self._folded_docs[idx]
            overlap = len(q_tokens & doc_tokens)
            lex_bonus = min(0.18, overlap * 0.045)
            base = float(sem_scores[idx]) if sem_scores is not None else 0.0
            score = base + lex_bonus
            ranked.append((score, spec))

        ranked.sort(key=lambda item: (-item[0], not item[1].enabled, item[1].tool_id))
        top_hits: list[ToolDiscoveryHit] = []
        executable: list[ToolDiscoveryHit] = []
        blocked: list[ToolDiscoveryHit] = []

        for score, spec in ranked[: max(1, top_k)]:
            can_run, _ = self.catalog.can_execute(spec.tool_id, role=role, has_project=has_project)
            hit = ToolDiscoveryHit(
                tool_id=spec.tool_id,
                rel_path=spec.rel_path,
                module=spec.module,
                batch_group=spec.batch_group,
                lifecycle_status=spec.lifecycle_status,
                enabled=spec.enabled,
                role_allowed=spec.role_allowed(role),
                score=round(score, 4),
                egress_policy=spec.egress_policy,
                summary=spec.summary or f"{spec.module}: GET {spec.rel_path}",
            )
            top_hits.append(hit)
            if can_run:
                executable.append(hit)
            elif not spec.enabled:
                blocked.append(hit)

        return ToolDiscoveryResult(
            executable=tuple(executable),
            blocked_candidates=tuple(blocked),
            all_top_hits=tuple(top_hits),
        )


class DynamicToolExecutor:
    """Bounded multi-step GET executor enforcing catalog lifecycle, role, and project scope."""

    def __init__(self, catalog: FullToolCatalog, gateway: LiveRoadGuardGateway) -> None:
        self.catalog = catalog
        self.gateway = gateway

    async def execute_plan(
        self,
        opaque_token: str,
        tool_ids: tuple[str, ...],
        *,
        max_calls: int = MAX_DYNAMIC_TOOL_CALLS_PER_TURN,
    ) -> dict[str, Any]:
        rec = self.gateway.get_session(opaque_token)
        executed: dict[str, dict[str, Any]] = {}
        denied: list[dict[str, str]] = []
        be_calls = 0
        cache_hits = 0

        for tid in tool_ids[: max(1, min(max_calls, MAX_DYNAMIC_TOOL_CALLS_PER_TURN))]:
            ok, reason = self.catalog.can_execute(
                tid,
                role=rec.role,
                has_project=rec.selected_project_id is not None,
            )
            if not ok:
                denied.append({"tool_id": tid, "reason": reason})
                continue
            spec = self.catalog.get(tid)
            assert spec is not None
            try:
                if spec.live_operation:
                    data, hit = await self.gateway.call_get(opaque_token, spec.live_operation)
                else:
                    data, hit = await self.gateway.call_catalog_get(
                        opaque_token,
                        spec.rel_path,
                        requires_project_scope=spec.requires_project_scope,
                    )
                executed[tid] = data
                be_calls += 0 if hit else 1
                cache_hits += 1 if hit else 0
            except LiveBEError as exc:
                denied.append({"tool_id": tid, "reason": f"be_error:{exc.code}"})

        return {
            "executed": executed,
            "denied": denied,
            "be_calls": be_calls,
            "cache_hits": cache_hits,
        }


def _extract_collection_items(payload: dict[str, Any]) -> list[Any] | None:
    for key in ("items", "members", "data", "results", "records", "tasks", "missions", "plans", "users", "drones"):
        val = payload.get(key)
        if isinstance(val, list):
            return val
    return None


def _summarize_item(item: Any) -> str:
    if not isinstance(item, dict):
        return str(item)
    name = (
        item.get("displayName")
        or item.get("fullName")
        or item.get("name")
        or item.get("title")
        or item.get("code")
        or item.get("email")
        or item.get("taskCode")
        or item.get("missionCode")
    )
    role = item.get("role") or item.get("projectRole") or item.get("roleCode")
    status = item.get("status") or item.get("state")
    parts: list[str] = []
    if name:
        parts.append(str(name))
    if role:
        parts.append(f"vai trò: {role}")
    if status:
        parts.append(f"trạng thái: {status}")
    return " — ".join(parts) if parts else "Bản ghi"


def render_dynamic_get_answer(
    executed: dict[str, dict[str, Any]],
    catalog: FullToolCatalog,
) -> tuple[str, list[dict[str, Any]]]:
    """Format verified read-only BE GET responses cleanly in Vietnamese without dumping raw JSON/UUIDs."""
    sections: list[str] = []
    citations: list[dict[str, Any]] = []
    for tid, payload in executed.items():
        spec = catalog.get(tid)
        rel_path = spec.rel_path if spec else tid
        label = friendly_tool_label(tid, rel_path, spec.summary if spec else "")
        citations.append({"source": f"RoadGuard GET {rel_path}", "tool_id": tid})

        items = _extract_collection_items(payload)
        total = payload.get("totalCount") or payload.get("total")
        if items is not None:
            count = int(total) if isinstance(total, int) else len(items)
            if count == 0:
                sections.append(f"- **{label}**: Hiện ghi nhận **0** bản ghi.")
            else:
                preview = "\n".join(f"  - {_summarize_item(row)}" for row in items[:10])
                more = f"\n  *(và {count - min(len(items), 10)} mục khác)*" if count > 10 else ""
                sections.append(f"- **{label}**: Ghi nhận **{count}** mục:\n{preview}{more}")
        else:
            scalar_bits = [
                f"{k}: {v}"
                for k, v in payload.items()
                if isinstance(v, (str, int, float, bool)) and "id" not in k.lower() and "token" not in k.lower()
            ][:6]
            if scalar_bits:
                sections.append(f"- **{label}**: " + "; ".join(scalar_bits))
            else:
                sections.append(f"- **{label}**: Đã truy xuất dữ liệu thành công từ RoadGuard BE.")

    header = "Dạ sếp, em đã truy xuất dữ liệu thực tế từ RoadGuard Backend:"
    return f"{header}\n" + "\n".join(sections), citations
