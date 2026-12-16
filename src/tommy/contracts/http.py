from typing import Literal

from pydantic import Field

from . import CONTRACT_VERSION
from .common import ActorContext, UTCDateTime, WireModel
from .tools import Capability


class Health(WireModel):
    status: Literal["ok"]
    stage: Literal["setup", "integration"]


class Capabilities(WireModel):
    version: Literal["1.0.0"] = CONTRACT_VERSION
    items: tuple[Capability, ...] = Field(max_length=32)


class DemoSessionRequest(WireModel):
    preset: Literal["pm", "sup"]


class DemoSessionResponse(WireModel):
    label: Literal["DEMO"] = "DEMO"
    actor: ActorContext
    session_token: str = Field(min_length=32, max_length=128)
    expires_at: UTCDateTime
