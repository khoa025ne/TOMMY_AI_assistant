"""Configurable Multi-Model Registry & Role-Based Routing for Tommy Level 3.5.

Supports independent configuration (via environment or explicit config) for:
- primary
- reasoning
- fallback
- nlu
- generation

Never hardcodes a single model ID or assumes all models cost 13 VND/request.
Each model entry tracks verified_unit_price_vnd (None until explicitly verified from provider billing).
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

ModelSlot = Literal["primary", "reasoning", "fallback", "nlu", "generation"]

DEFAULT_XAH_BASE_URL = "https://api.xah.io/v1"


@dataclass(frozen=True, slots=True)
class ModelSpec:
    alias: str
    model_id: str
    provider_base_url: str = DEFAULT_XAH_BASE_URL
    verified_unit_price_vnd: Decimal | None = None
    price_verified: bool = False
    supports_tool_calling: bool | None = None
    supports_structured_output: bool | None = None
    max_output_tokens: int = 1024
    notes: str = ""


BUILTIN_MODELS: dict[str, ModelSpec] = {
    "baseline": ModelSpec(
        alias="baseline",
        model_id="pandaka/deepseek-v4.1-flash-1017",
        provider_base_url=DEFAULT_XAH_BASE_URL,
        verified_unit_price_vnd=Decimal("13"),
        price_verified=True,
        supports_tool_calling=True,
        supports_structured_output=True,
        max_output_tokens=1024,
        notes="Baseline model verified at 13 VND/call via usage.x_ckey.cost.",
    ),
    "model_a": ModelSpec(
        alias="model_a",
        model_id="tuanxedich28/glm_5.3_flash",
        provider_base_url=DEFAULT_XAH_BASE_URL,
        verified_unit_price_vnd=None,
        price_verified=False,
        supports_tool_calling=None,
        supports_structured_output=None,
        max_output_tokens=1024,
        notes="Owner candidate Model A (GLM 5.3 Flash). Unit price & tool-calling require live probe verification.",
    ),
    "model_b": ModelSpec(
        alias="model_b",
        model_id="thanhnhan9023/deepseek-v4-flash-0731",
        provider_base_url=DEFAULT_XAH_BASE_URL,
        verified_unit_price_vnd=None,
        price_verified=False,
        supports_tool_calling=None,
        supports_structured_output=None,
        max_output_tokens=1024,
        notes="Owner candidate Model B (DeepSeek v4 Flash 0731). Unit price & tool-calling require live probe verification.",
    ),
}


@dataclass(frozen=True, slots=True)
class ModelRoutingConfig:
    primary: str = "baseline"
    reasoning: str = "baseline"
    fallback: str = "baseline"
    nlu: str = "baseline"
    generation: str = "baseline"

    @classmethod
    def from_environment(cls) -> "ModelRoutingConfig":
        return cls(
            primary=os.environ.get("TOMMY_MODEL_PRIMARY", "baseline").strip() or "baseline",
            reasoning=os.environ.get("TOMMY_MODEL_REASONING", "baseline").strip() or "baseline",
            fallback=os.environ.get("TOMMY_MODEL_FALLBACK", "baseline").strip() or "baseline",
            nlu=os.environ.get("TOMMY_MODEL_NLU", "baseline").strip() or "baseline",
            generation=os.environ.get("TOMMY_MODEL_GENERATION", "baseline").strip() or "baseline",
        )


class ModelRegistry:
    """Configuration-driven registry resolving ModelSlot -> ModelSpec without hardcoding."""

    def __init__(
        self,
        models: dict[str, ModelSpec] | None = None,
        routing: ModelRoutingConfig | None = None,
    ) -> None:
        self._models: dict[str, ModelSpec] = dict(BUILTIN_MODELS if models is None else models)
        self._by_id: dict[str, ModelSpec] = {m.model_id: m for m in self._models.values()}
        self.routing = routing or ModelRoutingConfig.from_environment()

    def register(self, spec: ModelSpec) -> None:
        self._models[spec.alias] = spec
        self._by_id[spec.model_id] = spec

    def get(self, key_or_model_id: str) -> ModelSpec:
        if key_or_model_id in self._models:
            return self._models[key_or_model_id]
        if key_or_model_id in self._by_id:
            return self._by_id[key_or_model_id]
        raise KeyError(f"Unknown model key or id: {key_or_model_id}")

    def resolve(self, slot: ModelSlot) -> ModelSpec:
        target = getattr(self.routing, slot)
        return self.get(target)

    def list_models(self) -> tuple[ModelSpec, ...]:
        return tuple(self._models.values())

    def to_status_dict(self) -> dict[str, object]:
        return {
            "routing": {
                "primary": self.resolve("primary").model_id,
                "reasoning": self.resolve("reasoning").model_id,
                "fallback": self.resolve("fallback").model_id,
                "nlu": self.resolve("nlu").model_id,
                "generation": self.resolve("generation").model_id,
            },
            "models": [
                {
                    "alias": m.alias,
                    "model_id": m.model_id,
                    "provider_base_url": m.provider_base_url,
                    "price_verified": m.price_verified,
                    "verified_unit_price_vnd": str(m.verified_unit_price_vnd) if m.verified_unit_price_vnd is not None else None,
                }
                for m in self._models.values()
            ],
        }
