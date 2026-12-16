"""Validate server-issued semantic actions for local preview and click."""

from collections.abc import Iterable
from dataclasses import dataclass
from typing import cast
from urllib.parse import quote, urlencode

from pydantic import BaseModel, TypeAdapter, ValidationError

from tommy.contracts.actions import (
    Action,
    ActionDecision,
    ApplyFilterAction,
    CopyContentAction,
    HighlightAction,
    OpenEntityAction,
    PrefillFormAction,
    ShowReportAction,
)
from tommy.contracts.common import (
    ElementId,
    EntityType,
    Provenance,
    Role,
    ScreenId,
    VerifiedContext,
)
from tommy.contracts.ports import CapabilityPort
from tommy.contracts.tools import CapabilityId

from .authorization import demo_scope, entity_in_scope, plain_text, same_context
from .projections import DEMO_STATES
from .results import Clock, utc_now

_ACTION = TypeAdapter[Action](cast("type[Action]", Action))
_ENTITY_SCREENS = {
    ScreenId.PROJECTS: EntityType.PROJECT,
    ScreenId.ALIGNMENT: EntityType.PROJECT,
    ScreenId.INCIDENTS: EntityType.INCIDENT,
    ScreenId.AI_REVIEW: EntityType.DEFECT,
    ScreenId.SURVEYS: EntityType.SURVEY,
    ScreenId.FAST_TRACK: EntityType.DEFECT,
    ScreenId.REPAIR_PROPOSALS: EntityType.REPAIR_PACKAGE,
    ScreenId.FIELD_TASKS: EntityType.FIELD_TASK,
}
_FILTER_SCREENS = {
    ScreenId.PROJECTS,
    ScreenId.SURVEYS,
    ScreenId.REPAIR_PROPOSALS,
    ScreenId.FIELD_TASKS,
    ScreenId.ACCEPTANCE,
}
_ELEMENT_SCREENS = {
    ElementId.WORK_QUEUE: {ScreenId.OVERVIEW, ScreenId.FIELD_TASKS},
    ElementId.PROJECT_FILTER: {ScreenId.PROJECTS},
    ElementId.COVERAGE_PANEL: {ScreenId.SURVEYS},
    ElementId.EVIDENCE_PANEL: {ScreenId.ACCEPTANCE, ScreenId.FIELD_TASKS},
    ElementId.STATUS_FILTER: _FILTER_SCREENS,
}


def _parse_action(action: object) -> Action:
    return _ACTION.validate_python(action.model_dump() if isinstance(action, BaseModel) else action)


@dataclass(frozen=True, init=False)
class ActionGrant:
    context: VerifiedContext
    action: Action

    def __init__(self, context: VerifiedContext, action: object) -> None:
        object.__setattr__(self, "context", context)
        object.__setattr__(self, "action", _parse_action(action))


@dataclass(frozen=True)
class ActionResolution:
    decision: ActionDecision
    preview_path: str | None = None


class ActionRegistry:
    def __init__(
        self,
        capabilities: CapabilityPort,
        grants: Iterable[ActionGrant] = (),
        *,
        clock: Clock = utc_now,
    ) -> None:
        self._capabilities = capabilities
        self._clock = clock
        self._grants: dict[tuple[str, str, str], ActionGrant] = {}
        for grant in grants:
            key = (
                grant.context.actor.actor_id,
                grant.context.actor.session_id,
                grant.action.action_id,
            )
            if key in self._grants:
                raise ValueError("duplicate server action ID")
            self._grants[key] = grant

    def issue(self, action: object, context: VerifiedContext) -> ActionDecision:
        """Register a semantic action produced by the server for a verified context."""
        return self._evaluate(action, context, issue=True)

    def validate(self, action: object, context: VerifiedContext) -> ActionDecision:
        return self._evaluate(action, context, issue=False)

    def _evaluate(
        self, candidate: object, context: VerifiedContext, *, issue: bool
    ) -> ActionDecision:
        try:
            action = _parse_action(candidate)
        except ValidationError:
            return ActionDecision(allowed=False, reason="invalid_action")
        if action.scope != context.scope or self._clock() >= action.expires_at:
            return ActionDecision(allowed=False, reason="stale_context")
        screen = _screen(action)
        if action.provenance != Provenance.DEMO or not demo_scope(
            context,
            project_required=screen not in {ScreenId.OVERVIEW, ScreenId.PROJECTS},
        ):
            return ActionDecision(allowed=False, reason="scope_forbidden")
        if context.entity is not None and not entity_in_scope(context.entity, context):
            return ActionDecision(allowed=False, reason="entity_forbidden")
        if not _valid_target(action, context):
            return ActionDecision(allowed=False, reason="target_forbidden")
        capability = self._capabilities.get(CapabilityId.NAVIGATION, context.actor)
        if (
            capability.capability_id != CapabilityId.NAVIGATION
            or not capability.configured
            or not capability.available
            or capability.provenance != Provenance.DEMO
        ):
            return ActionDecision(allowed=False, reason="navigation_unavailable")
        key = (context.actor.actor_id, context.actor.session_id, action.action_id)
        grant = (
            self._grants.setdefault(key, ActionGrant(context, action))
            if issue
            else self._grants.get(key)
        )
        if grant is None or action != grant.action or not same_context(grant.context, context):
            return ActionDecision(allowed=False, reason="unknown_action")
        return ActionDecision(allowed=True, reason="demo_preview", action=action)

    def resolve(self, action: object, context: VerifiedContext) -> ActionResolution:
        """FE calls again at click time with a fresh, server-verified context."""
        decision = self.validate(action, context)
        if decision.action is None or isinstance(decision.action, CopyContentAction):
            return ActionResolution(decision)
        screen = _screen(decision.action)
        if screen is None:
            return ActionResolution(decision)
        params = {"demo_screen": screen.value}
        if isinstance(decision.action, OpenEntityAction):
            params["demo_entity"] = decision.action.data.entity.entity_id
        if isinstance(decision.action, ShowReportAction):
            params["demo_report"] = decision.action.data.report_id
        return ActionResolution(decision, "/?" + urlencode(params, quote_via=quote))


def _screen(action: Action) -> ScreenId | None:
    if isinstance(action, CopyContentAction):
        return None
    if isinstance(action, ShowReportAction):
        return ScreenId.REPORTS
    return ScreenId(action.data.screen_id)


def _valid_target(action: Action, context: VerifiedContext) -> bool:
    if not plain_text(action.label):
        return False
    if isinstance(action, OpenEntityAction):
        return (
            _ENTITY_SCREENS.get(action.data.screen_id) == action.data.entity.entity_type
            and entity_in_scope(action.data.entity, context)
            and (
                action.data.entity.entity_type != EntityType.DEFECT or context.actor.role == Role.PM
            )
        )
    if isinstance(action, ApplyFilterAction):
        selected = action.data.filter
        return action.data.screen_id in _FILTER_SCREENS and selected.status_code in DEMO_STATES | {
            None
        }
    if isinstance(action, HighlightAction):
        return action.data.screen_id in _ELEMENT_SCREENS[action.data.element_id]
    if isinstance(action, PrefillFormAction):
        return (
            context.actor.role == Role.PM
            and action.data.screen_id == ScreenId.FIELD_TASKS
            and plain_text(action.data.draft_title)
            and plain_text(action.data.draft_notes)
        )
    if isinstance(action, CopyContentAction):
        return plain_text(action.data.content)
    return True
