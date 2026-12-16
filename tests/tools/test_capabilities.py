from pathlib import Path

import yaml

from tommy.contracts.common import ElementId, ScreenId
from tommy.contracts.tools import CapabilityId, ToolName
from tommy.tools.capabilities import SourceCapabilities

ROOT = Path(__file__).resolve().parents[2]


def catalog():
    return yaml.safe_load((ROOT / "integrations/roadguard/capabilities.yaml").read_text("utf-8"))


def test_source_mapping():
    inventory = catalog()
    assert set(inventory["tools"]) == set(ToolName)
    for entry in inventory["tools"].values():
        assert entry["source_locator"] and entry["source_version"]
        assert entry["roles"] and entry["required"] and entry["precondition"]
        assert entry["pagination"] and entry["error_policy"]
        assert entry["status"] in {"verified-source", "proposed", "unverified", "disabled"}
        assert entry["runtime_verified"] is False
        for operation in entry.get("operations", []):
            assert operation["method"] == "GET" and operation["path"].startswith("/api/v1/")
            assert operation["dto"] and operation["security"]


def test_disabled_proposed(context):
    for tool in ToolName:
        assert SourceCapabilities().get(tool, context.actor).available is False
    assert catalog()["tools"]["check_action_eligibility"]["status"] == "proposed"
    demo = SourceCapabilities(demo=True)
    assert demo.get(CapabilityId.ROADGUARD, context.actor).available
    assert demo.get(CapabilityId.ROADGUARD, None).available is False
    assert (
        demo.get(ToolName.LIST_PROJECTS, context.actor.model_copy(update={"demo": False})).available
        is False
    )
    assert demo.get(ToolName.CHECK_ACTION_ELIGIBILITY, context.actor).available is False
    assert demo.get(ToolName.GET_DIRECTIONS, context.actor).available is False


def test_handoff_gaps():
    gaps = catalog()["gaps"]
    assert {"auth_exchange", "deployment_contract", "project_entitlement"} <= set(gaps)
    assert all(gaps.values())


def test_navigation_source_inventory():
    data = yaml.safe_load((ROOT / "integrations/roadguard/navigation.yaml").read_text("utf-8"))
    assert data["runtime_verified"] is False
    assert set(data["screens"]) == set(ScreenId)
    assert set(data["elements"]) == set(ElementId)
    assert data["screens"]["map"]["status"] == "unverified"
    for screen in data["screens"].values():
        for role, path in screen.get("routes", {}).items():
            assert path.startswith(f"/{role.lower()}/")
