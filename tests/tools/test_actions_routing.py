import asyncio
from datetime import timedelta

import pytest
from conftest import NOW, Budget
from pydantic import ValidationError

from tommy.contracts.common import ActorContext, EntityRef, EntityType
from tommy.contracts.tools import RoutingQuery
from tommy.tools.capabilities import SourceCapabilities
from tommy.tools.executor import ScopedToolExecutor
from tommy.tools.navigation import ActionGrant, ActionRegistry
from tommy.tools.roadguard import MockRoadGuardRead
from tommy.tools.routing import (
    DEMO_DESTINATION,
    DEMO_ORIGIN,
    DisabledRouting,
    FixtureRouting,
    VerifiedRouteInput,
)


def action(context, kind="NAVIGATE", data=None, **changes):
    return dict(
        {
            "action_id": "demo-action",
            "label": "DEMO",
            "scope": context.scope.model_dump(),
            "provenance": "DEMO",
            "expires_at": NOW + timedelta(minutes=1),
            "evidence_ids": ["demo-evidence"],
            "type": kind,
            "data": data or {"screen_id": "timeline"},
        },
        **changes,
    )


def registry(context, payload, demo=True, now=NOW):
    return ActionRegistry(
        SourceCapabilities(demo=demo),
        (ActionGrant(context, payload),),
        clock=lambda: now,
    )


def query(**changes):
    return RoutingQuery.model_validate(
        dict(
            dict(
                origin=DEMO_ORIGIN,
                destination=DEMO_DESTINATION,
                travel_mode="car",
                preference="shortest",
            ),
            **changes,
        )
    )


def test_action_revision(context):
    original = action(context)
    nav = registry(context, original)
    result = nav.validate(original, context)
    assert result.allowed and result.action.scope == context.scope
    assert nav.resolve(original, context).preview_path == "/?demo_screen=timeline"
    stale = context.model_copy(update={"scope": context.scope.model_copy(update={"revision": 4})})
    assert nav.resolve(original, stale).decision.reason == "stale_context"
    assert (
        registry(context, original, now=NOW + timedelta(minutes=2))
        .validate(original, context)
        .allowed
        is False
    )
    assert nav.validate(action(context, action_id="demo-wrong"), context).allowed is False
    assert nav.validate(action(context, data={"screen_id": "projects"}), context).allowed is False
    assert registry(context, original, demo=False).validate(original, context).allowed is False


def test_server_issues_semantic_grant_once(context):
    nav = ActionRegistry(SourceCapabilities(demo=True), clock=lambda: NOW)
    original = action(context)
    changed = action(context, data={"screen_id": "projects"})
    other_session = context.model_copy(
        update={"actor": context.actor.model_copy(update={"session_id": "other-session"})}
    )
    assert not nav.resolve(original, context).decision.allowed
    assert nav.issue(original, context).allowed
    assert nav.issue(original, context).allowed
    assert not nav.issue(changed, context).allowed
    assert not nav.validate(original, other_session).allowed
    assert nav.resolve(original, context).preview_path == "/?demo_screen=timeline"
    assert not nav.resolve(changed, context).decision.allowed


@pytest.mark.parametrize(
    "data",
    [
        {"screen_id": "not_registered"},
        {"screen_id": "https://external.invalid"},
        {"screen_id": "timeline", "url": "https://external.invalid"},
        {"screen_id": "../projects"},
    ],
)
def test_action_rejects_external_or_unknown_targets(context, data):
    nav = registry(context, action(context))
    assert nav.validate(action(context, data=data), context).reason == "invalid_action"


def test_action_role_and_local_plain_text(context):
    sup = context.model_copy(
        update={
            "actor": ActorContext.model_validate(
                {
                    **context.actor.model_dump(),
                    "actor_id": "demo-sup",
                    "role": "SUP",
                }
            )
        }
    )
    draft = {
        "screen_id": "field_tasks",
        "draft_title": "DEMO kiểm tra",
        "draft_notes": "Bổ sung thông tin",
        "draft_only": True,
    }
    prefill = action(context, "PREFILL_FORM", draft)
    assert registry(context, prefill).validate(prefill, context).allowed
    assert not registry(sup, prefill).validate(prefill, sup).allowed
    invalid = action(context, "PREFILL_FORM", dict(draft, draft_only=False))
    assert not registry(context, prefill).validate(invalid, context).allowed
    safe = action(context, "COPY_CONTENT", {"content": "DEMO\nĐịa điểm: chưa có"})
    nav = registry(context, safe)
    assert nav.validate(safe, context).allowed and nav.resolve(safe, context).preview_path is None
    for content in [
        "<script>alert(1)</script>",
        "javascript:alert(1)",
        "http://example.invalid",
        "a\x00",
    ]:
        unsafe = action(context, "COPY_CONTENT", {"content": content})
        assert not registry(context, unsafe).validate(unsafe, context).allowed


def test_action_scoped_entity_and_other_variants(context):
    entity = EntityRef(entity_id="demo-task:7", entity_type=EntityType.FIELD_TASK)
    scoped = context.model_copy(update={"entity": entity})
    open_action = action(
        scoped, "OPEN_ENTITY", {"screen_id": "field_tasks", "entity": entity.model_dump()}
    )
    assert registry(scoped, open_action).resolve(open_action, scoped).preview_path == (
        "/?demo_screen=field_tasks&demo_entity=demo-task%3A7"
    )
    assert not registry(context, open_action).validate(open_action, context).allowed
    bad = action(
        scoped,
        "OPEN_ENTITY",
        {
            "screen_id": "field_tasks",
            "entity": {
                "entity_type": "field_task",
                "entity_id": "../secret",
            },
        },
    )
    assert not registry(scoped, open_action).validate(bad, scoped).allowed
    for kind, data in [
        ("APPLY_FILTER", {"screen_id": "field_tasks", "filter": {"status_code": "demo_open"}}),
        ("HIGHLIGHT_ELEMENT", {"screen_id": "surveys", "element_id": "coverage_panel"}),
        ("FOCUS_MAP", {"screen_id": "map", "center": DEMO_DESTINATION.model_dump()}),
        ("SHOW_REPORT", {"report_id": "demo-summary"}),
    ]:
        payload = action(context, kind, data)
        assert registry(context, payload).validate(payload, context).allowed
    mismatch = action(
        context,
        "HIGHLIGHT_ELEMENT",
        {
            "screen_id": "field_tasks",
            "element_id": "coverage_panel",
        },
    )
    assert not registry(context, mismatch).validate(mismatch, context).allowed


def test_routing_handoff(context):
    shortest = query()
    fastest = query(preference="fastest")
    offline = asyncio.run(DisabledRouting(clock=lambda: NOW).route(shortest, context))
    assert offline.distance_m is None and offline.eta_s is None and offline.status == "unavailable"
    first = asyncio.run(
        FixtureRouting(VerifiedRouteInput(context, shortest), demo=True, clock=lambda: NOW).route(
            shortest, context
        )
    )
    second = asyncio.run(
        FixtureRouting(VerifiedRouteInput(context, fastest), demo=True, clock=lambda: NOW).route(
            fastest, context
        )
    )
    assert first.distance_m < second.distance_m and first.eta_s > second.eta_s
    assert first.source.kind == "fixture" and first.provenance == "DEMO" and first.as_of == NOW
    assert "shortest" in first.source.locator and "fastest" in second.source.locator
    motorcycle = query(travel_mode="motorcycle")
    assert (
        asyncio.run(
            FixtureRouting(
                VerifiedRouteInput(context, motorcycle), demo=True, clock=lambda: NOW
            ).route(motorcycle, context)
        ).error.code
        == "unsupported"
    )
    assert (
        asyncio.run(
            FixtureRouting(
                VerifiedRouteInput(context, shortest), demo=True, available=False, clock=lambda: NOW
            ).route(shortest, context)
        ).error.code
        == "upstream_unavailable"
    )
    assert (
        asyncio.run(
            FixtureRouting(
                VerifiedRouteInput(context, shortest), demo=True, clock=lambda: NOW
            ).route(fastest, context)
        ).status
        == "forbidden"
    )
    for changes in [
        {"origin": None},
        {"origin": {"latitude": 91, "longitude": 10}},
        {"destination": [10, 20]},
        {"destination": {"latitude": 1, "longitude": -181}},
        {"origin": {"lat": 1, "lon": 2}},
        {"travel_mode": "plane"},
    ]:
        with pytest.raises(ValidationError):
            query(**changes)


def test_executor_handoff_and_draft(context):
    async def exercise():
        entity = EntityRef(entity_id="demo-task", entity_type=EntityType.FIELD_TASK)
        scoped = context.model_copy(update={"entity": entity})
        shortest = query()
        grant = VerifiedRouteInput(scoped, shortest)
        budget = Budget()
        executor = ScopedToolExecutor(
            scoped,
            SourceCapabilities(demo=True, routing_demo=True),
            MockRoadGuardRead(demo=True, clock=lambda: NOW),
            FixtureRouting(grant, demo=True, clock=lambda: NOW),
            route_grant=grant,
            clock=lambda: NOW,
        )

        async def execute(name, **args):
            return await executor.execute(
                dict(
                    name=name,
                    call_id=f"demo-{len(budget.calls)}",
                    context_revision=3,
                    arguments=args,
                ),
                scoped,
                budget,
            )

        absent = await execute(
            "prepare_handoff", entity=entity.model_dump(), route_evidence_id="demo-unknown"
        )
        assert absent.status == "partial" and "chưa có" in absent.draft_text
        route = await execute("get_directions", **shortest.model_dump())
        assert route.status == "success" and route.provenance == "DEMO"
        handoff = await execute(
            "prepare_handoff",
            entity=entity.model_dump(),
            route_evidence_id=route.evidence_ids[0],
            recipient_label="Tổ DEMO",
        )
        assert "demo-task" in handoff.draft_text and "Tổ DEMO" in handoff.draft_text
        assert " m" in handoff.draft_text and " s" in handoff.draft_text
        assert "://" not in handoff.draft_text
        assert handoff.provenance == "DEMO" and route.evidence_ids[0] in handoff.evidence_ids
        invalid = await execute(
            "prepare_handoff",
            entity=entity.model_dump(),
            recipient_label="https://external.invalid",
        )
        assert invalid.error.code == "invalid_request"
        draft = await execute("prepare_task_draft", title="Kiểm tra", entity=entity.model_dump())
        assert draft.status == "partial" and "chưa có" in draft.draft_text
        assert draft.provenance == "DEMO"

    asyncio.run(exercise())


def test_untrusted_route_link_rejected_at_tool_boundary(context):
    class RouteWithLink:
        async def route(self, route_query, trusted):
            good = await FixtureRouting(grant, demo=True, clock=lambda: NOW).route(
                route_query, trusted
            )
            source = good.source.model_copy(update={"locator": "https://external.invalid"})
            return good.model_copy(update={"source": source})

    shortest = query()
    grant = VerifiedRouteInput(context, shortest)
    executor = ScopedToolExecutor(
        context,
        SourceCapabilities(demo=True, routing_demo=True),
        MockRoadGuardRead(),
        RouteWithLink(),
        route_grant=grant,
        clock=lambda: NOW,
    )
    result = asyncio.run(
        executor.execute(
            dict(
                name="get_directions",
                call_id="demo-link",
                context_revision=3,
                arguments=shortest.model_dump(),
            ),
            context,
            Budget(),
        )
    )
    assert result.error.code == "upstream_unavailable" and not result.evidence_ids
