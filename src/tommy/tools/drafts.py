"""Plain-text local drafts assembled from scoped inputs and route evidence."""

from dataclasses import dataclass
from datetime import datetime, timedelta
from hashlib import sha256

from tommy.contracts.common import (
    Applicability,
    Provenance,
    SourceCitation,
    SourceKind,
    VerifiedContext,
)
from tommy.contracts.tools import (
    HandoffCall,
    OperationStatus,
    RoutingQuery,
    RoutingResult,
    TaskDraftCall,
    ToolName,
    ToolResult,
)

ROUTE_MAX_AGE = timedelta(minutes=15)


@dataclass(frozen=True)
class RouteEvidence:
    query: RoutingQuery
    result: RoutingResult


def local_draft(
    call: HandoffCall | TaskDraftCall,
    context: VerifiedContext,
    now: datetime,
    route: RouteEvidence | None = None,
) -> ToolResult:
    sources: tuple[SourceCitation, ...] = ()
    if isinstance(call, TaskDraftCall):
        args = call.arguments
        entity = args.entity.entity_id if args.entity else "chưa có"
        notes = args.notes or "chưa có"
        if len(notes) > 3400:
            notes = notes[:3400] + " [đã rút gọn]"
        text = (
            f"DEMO · Bản nháp công việc\nTên: {args.title}\nHồ sơ liên quan: {entity}\n"
            f"Ghi chú: {notes}\nNgười thực hiện: chưa có\nThời hạn: chưa có"
        )
    else:
        handoff = call.arguments
        recipient = handoff.recipient_label or "chưa có"
        if handoff.recipient_label:
            recipient += " (nhãn theo yêu cầu)"
        origin = destination = distance = eta = mode = "chưa có"
        if (
            route is not None
            and handoff.entity == context.entity
            and route.result.source is not None
            and 0 <= (now - route.result.as_of).total_seconds() <= ROUTE_MAX_AGE.total_seconds()
        ):
            start, finish = route.query.origin, route.query.destination
            origin = f"{start.latitude:g}, {start.longitude:g} (DEMO)"
            destination = f"{finish.latitude:g}, {finish.longitude:g} (DEMO)"
            if route.result.distance_m is not None:
                distance = f"{route.result.distance_m} m (DEMO)"
            if route.result.eta_s is not None:
                eta = f"{route.result.eta_s} s (DEMO)"
            criterion = "ngắn nhất" if route.query.preference == "shortest" else "nhanh nhất"
            mode = (
                f"{route.query.travel_mode.value} · {criterion} · {route.result.as_of.isoformat()}"
            )
            sources = (route.result.source,)
        text = (
            f"DEMO · Bản nháp bàn giao\nHồ sơ: {handoff.entity.entity_id}\nNgười nhận: {recipient}\n"
            f"Điểm đi: {origin}\nĐiểm đến: {destination}\nChế độ: {mode}\n"
            f"Quãng đường: {distance}\nThời gian dự kiến: {eta}\nLiên kết xác minh: chưa có"
        )

    name = ToolName(call.name)
    namespace = (
        context.actor.actor_id,
        context.actor.session_id,
        context.scope.model_dump_json(),
        name.value,
        text,
    )
    evidence_id = "demo-draft-" + sha256("\x00".join(namespace).encode()).hexdigest()[:32]
    sources = (
        SourceCitation(
            source_id=evidence_id,
            version="04-draft-v1",
            locator=f"fixture:{name.value}",
            kind=SourceKind.FIXTURE,
            timestamp=now,
            applicability=Applicability.UNKNOWN,
        ),
        *sources,
    )
    return ToolResult(
        call_id=call.call_id,
        name=name,
        scope=context.scope,
        as_of=now,
        status=OperationStatus.PARTIAL,
        provenance=Provenance.DEMO,
        sources=sources,
        evidence_ids=tuple(source.source_id for source in sources),
        draft_text=text,
    )
