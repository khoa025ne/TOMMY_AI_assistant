import shutil
from pathlib import Path

import pytest
import yaml

from tommy.contracts.common import Applicability
from tommy.intelligence.registry import MAX_PROMPT_BYTES, PolicyRegistry

ROOT = Path(__file__).resolve().parents[2]


def test_complete_registry():
    registry = PolicyRegistry.load(ROOT)
    assert len(registry.rules) == 20 and len(registry.skills) == 26
    assert all(rule.owner and rule.enforcement and rule.tests for rule in registry.rules.values())
    assert registry.policy_version == PolicyRegistry.load(ROOT).policy_version
    fragments = registry.instructions_for(("timeline-analysis",))
    assert len(fragments) == 2
    assert fragments[-1] == registry.skills["timeline-analysis"].instruction
    assert sum(len(part.encode("utf-8")) for part in fragments) <= MAX_PROMPT_BYTES
    assert "Superpowers" not in registry.system_prompt


def test_proposed_registry():
    registry = PolicyRegistry.load(ROOT)
    proposed_source = registry.sources["rc41.get-rc4.1.md"]
    assert proposed_source.applicability == Applicability.PROPOSED
    assert not proposed_source.runtime_approved
    assert all(not source.runtime_approved for source in registry.sources.values())


@pytest.fixture
def assets(tmp_path):
    for name in ("intelligence", "docs/blueprint", "contracts"):
        (tmp_path / name).mkdir(parents=True, exist_ok=True)
    for name in ("rules", "skills", "prompts"):
        shutil.copytree(ROOT / "intelligence" / name, tmp_path / "intelligence" / name)
    for name in ("docs/blueprint/source-manifest.json", "contracts/registry.json"):
        shutil.copyfile(ROOT / name, tmp_path / name)
    return tmp_path


@pytest.mark.parametrize("problem", ["duplicate", "missing", "source", "tool", "cycle", "owner"])
def test_invalid_registry_fails(assets, problem):
    file = assets / "intelligence/skills/index.yaml"
    data = yaml.safe_load(file.read_text(encoding="utf-8"))
    entry = data["items"][0]
    if problem == "duplicate":
        data["items"][1]["id"] = entry["id"]
    elif problem == "missing":
        data["items"].pop()
    elif problem == "source":
        entry["source_ids"] = ["unknown-source"]
    elif problem == "tool":
        entry["tools"] = ["approve_package"]
    elif problem == "owner":
        file = assets / "intelligence/rules/index.yaml"
        data = yaml.safe_load(file.read_text(encoding="utf-8"))
        data["items"][0]["owner"] = ["99"]
    else:
        entry["dependencies"] = [data["items"][1]["id"]]
        data["items"][1]["dependencies"] = [entry["id"]]
    file.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
    with pytest.raises(ValueError):
        PolicyRegistry.load(assets)


def test_registry_rejects_duplicate_yaml_keys(assets):
    file = assets / "intelligence/rules/index.yaml"
    file.write_text(file.read_text(encoding="utf-8") + "\nversion: 1.0.0\n", encoding="utf-8")
    with pytest.raises(ValueError, match="duplicate"):
        PolicyRegistry.load(assets)


def test_prompt_over_budget_is_rejected(assets):
    file = assets / "intelligence/prompts/system.md"
    file.write_text("chữ" * MAX_PROMPT_BYTES, encoding="utf-8")
    with pytest.raises(ValueError, match="budget"):
        PolicyRegistry.load(assets)


def test_pressure_examples_validate_trigger_and_exclusion():
    registry = PolicyRegistry.load(ROOT)
    for skill in registry.skills.values():
        assert skill.matches(skill.examples.happy), skill.id
        assert not skill.matches(skill.examples.pressure), skill.id
