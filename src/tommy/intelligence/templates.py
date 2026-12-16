"""Plain Vietnamese response formats for already validated, in-scope data."""

from datetime import datetime

from tommy.contracts.common import (
    Applicability,
    Fact,
    Label,
    Provenance,
    SafeError,
    SourceCitation,
    SourceKind,
    Text,
    WireModel,
)
from tommy.contracts.tools import OperationStatus, RoutingResult


class HandoffContent(WireModel):
    entity_label: Label
    recipient_label: Label | None = None
    notes: Text | None = None


def _demo_prefix(provenance: Provenance) -> str:
    return "[DEMO] " if provenance == Provenance.DEMO else ""


def _excerpt(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _section(heading: str, items: list[str], limit: int) -> tuple[str, ...]:
    if not items:
        return ()
    return heading, _excerpt("\n".join(items), limit)


def _fact_line(fact: Fact) -> str:
    value = fact.value
    if isinstance(value, bool):
        value = "Có" if value else "Không"
    unit = f" {fact.unit}" if fact.unit in {"m", "km", "s", "min"} else ""
    if fact.unit == "percent":
        unit = "%"
    return f"- {fact.label}: {_excerpt(str(value), 250)}{unit}"


def _cite(source: SourceCitation) -> str:
    locator = source.locator
    local_path = locator.startswith("/") or any(part in locator for part in ("://", ":/", "\\"))
    suffix = "" if local_path else f" · {locator}"
    return (
        f"- {source.source_id} · {source.version}{suffix} · "
        f"{source.applicability.value} · {source.timestamp.isoformat()}"
    )


def render_report(
    answer: str,
    *,
    facts: tuple[Fact, ...] = (),
    missing: tuple[str, ...] = (),
    next_step: str | None = None,
    sources: tuple[SourceCitation, ...] = (),
    as_of: datetime,
    provenance: Provenance,
) -> str:
    lines = [f"{_demo_prefix(provenance)}{_excerpt(answer, 400)}"]
    valid_sources = tuple(
        source
        for source in sources
        if provenance == Provenance.DEMO or source.kind != SourceKind.FIXTURE
    )
    current_evidence = any(
        source.applicability == Applicability.CURRENT for source in valid_sources
    )
    lines.extend(
        _section(
            "Dữ kiện đã xác minh",
            [_fact_line(fact) for fact in facts if fact.state == "known" and current_evidence],
            1300,
        )
    )
    unavailable = (
        *missing,
        *(fact.label for fact in facts if fact.state != "known" or not current_evidence),
    )
    lines.extend(
        _section(
            "Thông tin cần bổ sung hoặc xác minh lại", [f"- {name}" for name in unavailable], 600
        )
    )
    if next_step:
        lines.extend(("Bước tiếp theo", _excerpt(next_step, 400)))
    lines.append(f"Cập nhật đến {as_of.isoformat()}.")
    if valid_sources:
        lines.extend(_section("Nguồn", [_cite(source) for source in valid_sources], 1000))
    else:
        lines.append("Chưa có nguồn được xác minh.")
    return "\n".join(lines)


def render_handoff(
    content: HandoffContent,
    *,
    route: RoutingResult | None = None,
    provenance: Provenance = Provenance.VERIFIED,
) -> str:
    lines = [f"{_demo_prefix(provenance)}Bàn giao {content.entity_label}"]
    if content.recipient_label:
        lines.append(f"Người nhận: {content.recipient_label}")
    if content.notes:
        lines.append(_excerpt(content.notes, 3000))
    if (
        route
        and route.status in {OperationStatus.SUCCESS, OperationStatus.PARTIAL}
        and route.provenance == provenance
        and route.source
        and route.source.applicability == Applicability.CURRENT
        and (provenance == Provenance.DEMO or route.source.kind == SourceKind.ROUTING)
    ):
        if route.distance_m is not None:
            lines.append(f"Quãng đường theo nguồn: {route.distance_m} m")
        if route.eta_s is not None:
            lines.append(f"Thời gian theo nguồn: {route.eta_s} giây")
        lines.append(f"Nguồn tuyến {route.source.source_id} · {route.as_of.isoformat()}")
    return "\n".join(lines)


def render_error(error: SafeError) -> str:
    message = "Em chưa lấy được kết quả cho yêu cầu này."
    return f"{message} Sếp có thể thử lại." if error.retryable else message
