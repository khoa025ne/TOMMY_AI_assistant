"""Pure checks shared by the offline adapters and executor."""

import re
import unicodedata
from typing import cast

from pydantic import BaseModel, TypeAdapter

from tommy.contracts.common import EntityRef, EntityType, ErrorCode, Role, VerifiedContext
from tommy.contracts.tools import (
    ActionEligibilityCall,
    DefectDetailsCall,
    DroneMissionsCall,
    FieldResultsCall,
    HandoffCall,
    ListProjectsCall,
    RepairStatusCall,
    ReportCall,
    TaskDraftCall,
    ToolCall,
)

from .capabilities import DEMO_PROJECT, is_demo_actor

_CALL = TypeAdapter[ToolCall](cast("type[ToolCall]", ToolCall))
_ACTIVE_TEXT = re.compile(
    r"://|\b(?:javascript|data|file|vbscript|mailto|tel|sms|intent|geo)\s*:|[<>]",
    re.IGNORECASE,
)


def parse_tool_call(call: object) -> ToolCall:
    return _CALL.validate_python(call.model_dump() if isinstance(call, BaseModel) else call)


def plain_text(text: str) -> bool:
    return (
        bool(text.strip())
        and not _ACTIVE_TEXT.search(text)
        and all(
            char in "\n\t" or unicodedata.category(char) not in {"Cc", "Cf", "Cs", "Zl", "Zp"}
            for char in text
        )
    )


def demo_scope(context: VerifiedContext, *, project_required: bool = True) -> bool:
    project = context.scope.project_id
    return is_demo_actor(context.actor) and (
        (
            project == DEMO_PROJECT
            and (context.entity is None or context.entity.entity_id.startswith("demo-"))
        )
        or (not project_required and project is None and context.entity is None)
    )


def same_context(first: VerifiedContext, current: VerifiedContext) -> bool:
    return (
        first.scope == current.scope
        and first.entity == current.entity
        and first.screen_id == current.screen_id
        and first.filter == current.filter
        and first.actor.actor_id == current.actor.actor_id
        and first.actor.session_id == current.actor.session_id
        and first.actor.role == current.actor.role
        and first.actor.demo == current.actor.demo
        and set(first.actor.permitted_project_ids) == set(current.actor.permitted_project_ids)
    )


def entity_in_scope(entity: EntityRef, context: VerifiedContext) -> bool:
    return context.scope.project_id is not None and (
        entity.entity_id == context.scope.project_id
        if entity.entity_type == EntityType.PROJECT
        else entity == context.entity
    )


def authorize_call(call: ToolCall, context: VerifiedContext) -> ErrorCode | None:
    if call.context_revision != context.scope.revision:
        return ErrorCode.STALE_CONTEXT
    project = context.scope.project_id
    if not (
        (isinstance(call, ListProjectsCall) and project is None)
        or project in context.actor.permitted_project_ids
    ):
        return ErrorCode.FORBIDDEN
    if context.entity is not None and not entity_in_scope(context.entity, context):
        return ErrorCode.FORBIDDEN

    entity = None
    role = context.actor.role
    if isinstance(call, DefectDetailsCall):
        if role != Role.PM:
            return ErrorCode.FORBIDDEN
        entity = EntityRef(entity_type=EntityType.DEFECT, entity_id=call.arguments.defect_id)
    elif isinstance(call, DroneMissionsCall):
        if role != Role.PM:
            return ErrorCode.FORBIDDEN
    elif isinstance(call, FieldResultsCall):
        entity = EntityRef(entity_type=EntityType.FIELD_TASK, entity_id=call.arguments.task_id)
    elif isinstance(call, RepairStatusCall) and call.arguments.package_id is not None:
        entity = EntityRef(
            entity_type=EntityType.REPAIR_PACKAGE, entity_id=call.arguments.package_id
        )
    elif isinstance(call, ActionEligibilityCall):
        required_role = Role.PM if call.arguments.criterion == "fast_track" else Role.SUP
        expected_type = (
            EntityType.DEFECT
            if call.arguments.criterion == "fast_track"
            else EntityType.REPAIR_PACKAGE
        )
        entity = call.arguments.entity
        if role != required_role or entity.entity_type != expected_type:
            return ErrorCode.FORBIDDEN
    elif isinstance(call, HandoffCall):
        entity = call.arguments.entity
        recipient = call.arguments.recipient_label
        if recipient is not None and ("@" in recipient or not plain_text(recipient)):
            return ErrorCode.INVALID_REQUEST
    elif isinstance(call, TaskDraftCall):
        entity = call.arguments.entity
        if role != Role.PM:
            return ErrorCode.FORBIDDEN
        if not plain_text(call.arguments.title) or (
            call.arguments.notes is not None and not plain_text(call.arguments.notes)
        ):
            return ErrorCode.INVALID_REQUEST
    elif isinstance(call, ReportCall) and call.arguments.report_kind == "acceptance":
        if role != Role.SUP:
            return ErrorCode.FORBIDDEN
    elif isinstance(call, ReportCall) and call.arguments.report_kind == "coverage":
        if role != Role.PM:
            return ErrorCode.FORBIDDEN

    if entity is not None and not entity_in_scope(entity, context):
        return ErrorCode.FORBIDDEN
    return None
