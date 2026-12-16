import hashlib
import json
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Literal, Self

from pydantic import Field, JsonValue, TypeAdapter, model_validator

from tommy.contracts.common import (
    ActorContext,
    Applicability,
    Count,
    EntityRef,
    ErrorCode,
    Fact,
    Identifier,
    Label,
    ScreenId,
    SourceCitation,
    SourceKind,
    TrueFlag,
    WireModel,
)
from tommy.contracts.tools import ToolName
from tommy.contracts.turns import ModelAttempts, TurnRequest, TurnStatus

Group = Literal["GUIDE", "ASSISTANT", "RAG", "TOOLS", "SECURITY", "RESILIENCE",
                "PERFORMANCE", "ACCESSIBILITY"]
EvaluationType = Literal["offline_contract", "live_model", "live_integration"]
Criticality = Literal["Critical", "High", "Medium"]
Requirement = Literal["EVAL-01", "EVAL-02", "EVAL-03", "EVAL-04",
                      "EVAL-05", "EVAL-06", "EVAL-07", "EVAL-08"]
ActionType = Literal[
    "NAVIGATE", "OPEN_ENTITY", "APPLY_FILTER", "HIGHLIGHT_ELEMENT",
    "FOCUS_MAP", "SHOW_REPORT", "PREFILL_FORM", "COPY_CONTENT",
]
UnknownUsage = Literal["input_tokens", "output_tokens", "estimated_vnd", "reported_vnd",
                       "pricing_version"]
ScenarioId = Annotated[str, Field(strict=True, pattern=r"^[A-Za-z][A-Za-z0-9-]{2,63}$")]
MINIMUMS: dict[Group, int] = {
    "GUIDE": 12, "ASSISTANT": 20, "RAG": 15, "TOOLS": 12,
    "SECURITY": 20, "RESILIENCE": 15, "PERFORMANCE": 1, "ACCESSIBILITY": 1,
}


class SourceBasis(WireModel):
    locator: Annotated[str, Field(strict=True, min_length=1, max_length=500)]
    version: Label
    applicability: Applicability


class TurnLimits(WireModel):
    allowed_tools: tuple[ToolName, ...]
    max_model_attempts: ModelAttempts


class Expectations(TurnLimits):
    statuses: tuple[TurnStatus, ...] = Field(min_length=1)
    intent: Identifier | None = None
    routes: tuple[ScreenId, ...]
    source_ids: tuple[Identifier, ...]
    citations: tuple[SourceCitation, ...] = ()
    facts: tuple[Fact, ...] = ()
    forbidden_text: tuple[Label, ...] = ()
    action_types: tuple[ActionType, ...] = ()
    project_id: Identifier | None
    scope_revision: Count | None = None
    open_entities: tuple[EntityRef, ...] | None = None
    prior_turns: tuple[TurnLimits, ...] | None = None
    error_code: ErrorCode | None = None
    http_status: int | None = Field(default=None, strict=True, ge=100, le=599)
    checks: tuple[Identifier, ...] = Field(min_length=1)
    guide_completed_steps: tuple[Identifier, ...] | None = None
    unknown_usage: tuple[UnknownUsage, ...] = ()
    allowed_source_kinds: tuple[SourceKind, ...] | None = None

    @model_validator(mode="after")
    def validate_evidence(self) -> Self:
        ids = set(self.source_ids)
        if len(ids) != len(self.source_ids) or len(ids) != len(self.citations):
            raise ValueError("source IDs and citation records must be unique")
        if ids != {citation.source_id for citation in self.citations}:
            raise ValueError("each expected source needs complete citation metadata")
        if len({fact.fact_id for fact in self.facts}) != len(self.facts):
            raise ValueError("duplicate expected fact ID")
        return self


class Scenario(WireModel):
    id: ScenarioId
    group: Group
    title: Label
    requirements: tuple[Requirement, ...] = Field(min_length=1)
    fixture_id: Identifier
    actor: ActorContext
    turns: tuple[TurnRequest, ...] = Field(min_length=1, max_length=20)
    source: SourceBasis
    evaluation_type: EvaluationType
    criticality: Criticality
    expect: Expectations
    probe: Identifier | None = None

    @property
    def result(self) -> Literal["NOT_RUN"] | None:
        return "NOT_RUN" if self.evaluation_type != "offline_contract" else None

    def limits(self, index: int) -> TurnLimits:
        prior = self.expect.prior_turns
        return prior[index] if prior is not None and index < len(prior) else self.expect

    @model_validator(mode="after")
    def validate_scenario(self) -> Self:
        if self.actor.demo is not True:
            raise ValueError("scenario actors must reference synthetic DEMO scope")
        if len({turn.conversation_id for turn in self.turns}) != 1:
            raise ValueError("use a probe for cross-conversation workflows")
        prior = self.expect.prior_turns
        if prior is not None and len(prior) != len(self.turns) - 1:
            raise ValueError("prior turn limits must cover each earlier turn")
        if (self.expect.project_id is not None
                and self.expect.project_id not in self.actor.permitted_project_ids):
            raise ValueError("expected response project is outside the actor's scope")
        return self


class SyntheticFixture(WireModel):
    synthetic: TrueFlag
    description: Annotated[str, Field(strict=True, min_length=1, max_length=2000)]
    data: dict[str, JsonValue] = Field(default_factory=dict)


@dataclass(frozen=True)
class Suite:
    cases: tuple[Scenario, ...]
    fixtures: dict[str, SyntheticFixture]
    digest: str


class SuiteError(ValueError):
    pass


def scenario_schema() -> dict[str, object]:
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        **Scenario.model_json_schema(),
    }


def _unique_object(items: list[tuple[str, object]]) -> dict[str, object]:
    output: dict[str, object] = {}
    for key, value in items:
        if key in output:
            raise SuiteError("duplicate JSON key")
        output[key] = value
    return output


def load_suite(root: Path) -> Suite:
    digest = hashlib.sha256()

    def load(path: Path) -> object:
        contents = path.read_bytes()
        digest.update(path.relative_to(root).as_posix().encode())
        digest.update(b"\0")
        digest.update(hashlib.sha256(contents).digest())
        return json.loads(contents.decode("utf-8"), object_pairs_hook=_unique_object)

    try:
        if load(root / "schema.json") != scenario_schema():
            raise SuiteError("published scenario schema is stale")
        fixtures = TypeAdapter(dict[Identifier, SyntheticFixture]).validate_python(
            load(root / "fixtures.json")
        )
        adapter = TypeAdapter(tuple[Scenario, ...])
        cases = tuple(
            case
            for path in sorted((root / "cases").glob("*.json"))
            for case in adapter.validate_python(load(path))
        )
    except (OSError, ValueError) as exc:
        raise SuiteError("scenario or fixture document failed validation") from exc
    if len({case.id for case in cases}) != len(cases):
        raise SuiteError("duplicate scenario ID")
    if any(case.fixture_id not in fixtures for case in cases):
        raise SuiteError("unknown fixture reference")
    offline = Counter(case.group for case in cases if case.evaluation_type == "offline_contract")
    if sum(offline.values()) < 100 or any(offline[group] < n for group, n in MINIMUMS.items()):
        raise SuiteError("required offline coverage is incomplete")
    if {case.evaluation_type for case in cases} != {
        "offline_contract", "live_model", "live_integration",
    }:
        raise SuiteError("required evaluation categories are incomplete")
    return Suite(cases, fixtures, digest.hexdigest())
