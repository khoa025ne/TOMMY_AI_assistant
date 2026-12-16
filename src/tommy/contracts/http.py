from typing import Literal

from pydantic import Field

from . import CONTRACT_VERSION
from .actions import ActionDecision
from .common import (
    ActorContext,
    Count,
    EntityRef,
    Identifier,
    Scope,
    TrueFlag,
    UTCDateTime,
    WireModel,
)
from .tools import Capability


class Health(WireModel):
    status: Literal["ok"]
    stage: Literal["setup", "integration"]


class Capabilities(WireModel):
    version: Literal["1.1.0"] = CONTRACT_VERSION
    items: tuple[Capability, ...] = Field(max_length=32)


class DemoSessionRequest(WireModel):
    preset: Literal["pm", "sup"]


class DemoSessionResponse(WireModel):
    label: Literal["DEMO"] = "DEMO"
    actor: ActorContext
    session_token: str = Field(min_length=32, max_length=128)
    expires_at: UTCDateTime


class ClientCancellation(WireModel):
    scope: Scope
    client_turn_id: Identifier


class ContextSwitch(WireModel):
    revision: Count
    entity: EntityRef | None = None


class ActionConfirmation(WireModel):
    scope: Scope
    turn_id: Identifier
    action_id: Identifier
    confirmed: TrueFlag


class ActionPreview(WireModel):
    decision: ActionDecision
    preview_path: str | None = None


class GuideCheck(WireModel):
    scope: Scope
    course_id: Identifier
    version: Identifier
    step_id: Identifier
