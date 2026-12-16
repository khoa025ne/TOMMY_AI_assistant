"""Load immutable, versioned lane policy from explicitly supplied local assets."""

import hashlib
import json
import re
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Annotated, Literal

import yaml
from pydantic import Field
from yaml.nodes import MappingNode

from tommy.contracts import CONTRACT_VERSION
from tommy.contracts.common import (
    Applicability,
    ElementId,
    Identifier,
    Mode,
    Role,
    ScreenId,
    Text,
    WireModel,
)
from tommy.contracts.tools import ToolName

MAX_SKILLS = 3
MAX_INSTRUCTION_BYTES = 600
MAX_GUIDANCE_BYTES = 360
MAX_PROMPT_BYTES = 3600
RULE_IDS = tuple(f"R{i:02d}" for i in range(1, 21))
SKILL_IDS = (
    "intent-detection",
    "context-resolution",
    "knowledge-retrieval",
    "data-verification",
    "response-composition",
    "pm-onboarding",
    "supervisor-onboarding",
    "guided-navigation",
    "mobile-workflow-explainer",
    "project-analysis",
    "timeline-analysis",
    "drone-operations",
    "defect-analysis",
    "repair-management",
    "field-coordination",
    "approval-assistance",
    "acceptance-assistance",
    "smart-navigation",
    "report-generation",
    "task-planning",
    "gis-routing",
    "handoff-composer",
    "tool-selection",
    "cost-optimization",
    "security-guard",
    "error-recovery",
)
RULE_PRIORITY = {"authority": 50, "hard": 40, "business": 30, "mode": 20, "style": 10}
RULE_SOURCES = frozenset(
    {
        "product.md",
        "architecture.md",
        "contracts.md",
        "rules-skills.md",
        "security.md",
        "cost-performance.md",
        "test-strategy.md",
        "business-map.md",
        "knowledge-policy.md",
        "integration-boundary.md",
    }
)
Lane = Literal["01", "02", "03", "04", "05", "06", "07"]
ContextKey = Literal["project", "entity", "defect", "repair_package", "person", "route"]
SkillType = Literal["local", "course", "retrieval", "tool"]
TestId = Annotated[str, Field(pattern=r"^INT-(0[1-9]|10)$")]


def fold(text: str) -> str:
    plain = unicodedata.normalize("NFKD", text.casefold()).replace("đ", "d")
    return "".join(char for char in plain if not unicodedata.combining(char))


def normalize(text: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", fold(text)))


def contains_phrase(normalized: str, phrase: str) -> bool:
    return f" {normalize(phrase)} " in f" {normalized} "


class Rule(WireModel):
    id: Identifier
    title: Text
    version: Literal["1.0.0"]
    tier: Literal["authority", "hard", "business", "mode", "style"]
    priority: int = Field(strict=True)
    modes: tuple[Mode, ...] = Field(min_length=1)
    model_instruction: Text
    enforcement: Text
    owner: tuple[Lane, ...] = Field(min_length=1)
    source: str
    example: Text
    failure: Text
    tests: tuple[TestId, ...] = Field(min_length=1)


class SkillExamples(WireModel):
    happy: Text
    pressure: Text
    expected_pressure: Text


class Skill(WireModel):
    id: Identifier
    stable_id: Identifier
    version: Literal["1.0.0"]
    category: Literal["foundation", "training", "operations", "productivity", "system"]
    execution: SkillType
    triggers: tuple[Text, ...] = Field(min_length=1)
    negative_triggers: tuple[Text, ...] = Field(min_length=1)
    roles: tuple[Role, ...] = Field(min_length=1)
    modes: tuple[Mode, ...] = Field(min_length=1)
    context: tuple[ContextKey, ...]
    source_ids: tuple[Identifier, ...]
    lookup: Text
    tools: tuple[ToolName, ...]
    dependencies: tuple[Identifier, ...]
    algorithm: tuple[Text, ...] = Field(min_length=2)
    instruction: Text
    output: Text
    no_data: Text
    error: Text
    budget: tuple[int, int]
    examples: SkillExamples
    tests: tuple[TestId, ...] = Field(min_length=1)

    def excludes(self, message: str) -> bool:
        normalized = normalize(message)
        return any(contains_phrase(normalized, term) for term in self.negative_triggers)

    def matches(self, message: str) -> bool:
        normalized = normalize(message)
        return not self.excludes(message) and any(
            contains_phrase(normalized, term) for term in self.triggers
        )


class _Rules(WireModel):
    version: Literal["1.0.0"]
    contract_version: Literal["1.1.0"]
    items: tuple[Rule, ...]


class _Skills(WireModel):
    version: Literal["1.0.0"]
    contract_version: Literal["1.1.0"]
    items: tuple[Skill, ...]


class _UniqueLoader(yaml.SafeLoader):
    def construct_mapping(self, node: MappingNode, deep: bool = False) -> dict[object, object]:
        keys: set[object] = set()
        for key_node, _ in node.value:
            key = self.construct_object(key_node)
            if not isinstance(key, str):
                raise ValueError("registry YAML keys must be strings")
            if key in keys:
                raise ValueError(f"duplicate registry YAML key {key}")
            keys.add(key)
        return super().construct_mapping(node, deep)


class SourceReference(WireModel):
    source_id: str
    applicability: Applicability = Field(validation_alias="status")
    version: Text
    sha256: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    approval: Literal["research_only", "approved"]
    roles: tuple[str, ...] = Field(min_length=1)

    @property
    def runtime_approved(self) -> bool:
        return self.approval == "approved"


class _SourceManifest(WireModel):
    runtime_ingestion_approved: bool = Field(strict=True)
    sources: tuple[SourceReference, ...]


def _distinct(values: tuple[object, ...], label: str) -> None:
    if len(set(values)) != len(values):
        raise ValueError(f"duplicate {label}")


def _validate_skills(skills: Mapping[str, Skill], sources: Mapping[str, SourceReference]) -> None:
    visited: set[str] = set()

    def visit(skill_id: str, ancestors: frozenset[str]) -> None:
        if skill_id in ancestors:
            raise ValueError(f"circular skill dependency at {skill_id}")
        if skill_id in visited:
            return
        for required in skills[skill_id].dependencies:
            visit(required, ancestors | {skill_id})
        visited.add(skill_id)

    for number, skill_id in enumerate(SKILL_IDS, 1):
        skill = skills[skill_id]
        if skill.stable_id != f"S{number:02d}":
            raise ValueError(f"unexpected stable ID for {skill.id}")
        if set(skill.source_ids) - sources.keys() or set(skill.dependencies) - skills.keys():
            raise ValueError(f"unknown reference in {skill.id}")
        if (skill.execution == "tool") != bool(skill.tools):
            raise ValueError(f"invalid tool configuration in {skill.id}")
        if skill.execution in {"retrieval", "course"} and not skill.source_ids:
            raise ValueError(f"missing sources in {skill.id}")
        for values in (skill.roles, skill.modes, skill.tools, skill.source_ids, skill.dependencies):
            _distinct(values, skill.id)
        if not all(normalize(term) for term in (*skill.triggers, *skill.negative_triggers)):
            raise ValueError(f"blank trigger in {skill.id}")
        if not skill.matches(skill.examples.happy) or not skill.excludes(skill.examples.pressure):
            raise ValueError(f"invalid pressure examples in {skill.id}")
        if not 0 <= skill.budget[0] <= skill.budget[1] <= 3:
            raise ValueError(f"invalid attempt budget for {skill.id}")
        if len(skill.instruction.encode("utf-8")) > MAX_INSTRUCTION_BYTES:
            raise ValueError(f"prompt budget exceeded by {skill.id}")
        visit(skill_id, frozenset())


@dataclass(frozen=True, slots=True)
class PolicyRegistry:
    policy_version: str
    system_prompt: str
    rules: Mapping[str, Rule]
    skills: Mapping[str, Skill]
    sources: Mapping[str, SourceReference]
    runtime_ingestion_approved: bool

    @classmethod
    def load(cls, workspace: Path) -> "PolicyRegistry":
        names = (
            "intelligence/rules/index.yaml",
            "intelligence/skills/index.yaml",
            "intelligence/prompts/system.md",
            "docs/blueprint/source-manifest.json",
            "contracts/registry.json",
        )
        files = tuple((workspace / name).read_bytes() for name in names)
        try:
            rule_index = _Rules.model_validate(yaml.load(files[0], Loader=_UniqueLoader))
            skill_index = _Skills.model_validate(yaml.load(files[1], Loader=_UniqueLoader))
        except yaml.YAMLError as error:
            raise ValueError("invalid policy YAML") from error
        system = files[2].decode("utf-8").strip()
        if not system or len(system.encode("utf-8")) > (
            MAX_PROMPT_BYTES - MAX_SKILLS * (MAX_INSTRUCTION_BYTES + 2) - MAX_GUIDANCE_BYTES - 2
        ):
            raise ValueError("system prompt budget exceeded or empty")
        manifest = _SourceManifest.model_validate_json(files[3], extra="ignore")
        frozen = json.loads(files[4])
        if (
            frozen["version"] != CONTRACT_VERSION
            or set(frozen["tools"]) != set(ToolName)
            or set(frozen["screens"]) != set(ScreenId)
            or set(frozen["elements"]) != set(ElementId)
            or "NAVIGATE" not in frozen["actions"]
        ):
            raise ValueError("incompatible frozen semantic registry")
        _distinct(tuple(rule.id for rule in rule_index.items), "rule ID")
        _distinct(tuple(skill.id for skill in skill_index.items), "skill ID")
        _distinct(tuple(source.source_id for source in manifest.sources), "source ID")
        rules = {rule.id: rule for rule in rule_index.items}
        skills = {skill.id: skill for skill in skill_index.items}
        sources = {source.source_id: source for source in manifest.sources}
        if rules.keys() != set(RULE_IDS) or skills.keys() != set(SKILL_IDS):
            raise ValueError("rule or skill IDs do not match the frozen lane inventory")
        for rule in rules.values():
            if rule.source not in RULE_SOURCES or rule.priority != RULE_PRIORITY[rule.tier]:
                raise ValueError(f"invalid source or priority for {rule.id}")
        _validate_skills(skills, sources)
        digest = hashlib.sha256()
        for name, content in zip(names, files, strict=True):
            digest.update(name.encode("utf-8"))
            digest.update(hashlib.sha256(content.replace(b"\r\n", b"\n")).digest())
        return cls(
            f"{rule_index.version}:{digest.hexdigest()}",
            system,
            MappingProxyType(rules),
            MappingProxyType(skills),
            MappingProxyType(sources),
            manifest.runtime_ingestion_approved,
        )

    def instructions_for(
        self, skill_ids: tuple[str, ...], *, guidance: str | None = None
    ) -> tuple[str, ...]:
        _distinct(skill_ids, "selected skill")
        if len(skill_ids) > MAX_SKILLS or any(key not in self.skills for key in skill_ids):
            raise ValueError("invalid selected skill IDs or prompt budget")
        if guidance is not None and len(guidance.encode("utf-8")) > MAX_GUIDANCE_BYTES:
            raise ValueError("plan guidance exceeds prompt budget")
        return (
            self.system_prompt,
            *(self.skills[key].instruction for key in skill_ids),
            *((guidance,) if guidance is not None else ()),
        )
