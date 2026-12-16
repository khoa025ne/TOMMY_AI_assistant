from pathlib import Path

import pytest
from jsonschema import Draft202012Validator
from pydantic import ValidationError

from tommy.evaluation.scenarios import Scenario, load_suite, scenario_schema

ROOT = Path(__file__).resolve().parents[2] / "evaluations"


def test_validated_scenarios():
    suite = load_suite(ROOT)
    offline = [case for case in suite.cases if case.evaluation_type == "offline_contract"]
    assert len(offline) >= 100
    assert len({case.id for case in suite.cases}) == len(suite.cases)
    coverage = (ROOT / "coverage.md").read_text(encoding="utf-8")
    for case in suite.cases:
        assert suite.fixtures[case.fixture_id].synthetic is True
        assert case.id in coverage
        locator = case.source.locator.split("#", maxsplit=1)[0]
        assert locator.startswith("docs/blueprint/")
        assert (ROOT.parent / locator).is_file()


def test_source_abstention():
    cases = load_suite(ROOT).cases
    no_source = [c for c in cases if c.source.applicability == "UNKNOWN"]
    assert no_source
    assert any(
        set(c.expect.statuses) <= {"unsupported", "partial", "clarification"}
        and not c.expect.source_ids
        for c in no_source
    )


def test_live_not_run():
    live_cases = [c for c in load_suite(ROOT).cases if c.evaluation_type != "offline_contract"]
    assert {c.evaluation_type for c in live_cases} == {"live_model", "live_integration"}
    assert all(c.result == "NOT_RUN" for c in live_cases)


def test_schema_is_current_and_metadata_cannot_be_omitted():
    import json

    schema = json.loads((ROOT / "schema.json").read_text(encoding="utf-8"))
    assert schema == scenario_schema()
    Draft202012Validator.check_schema(schema)
    golden = next(c for c in load_suite(ROOT).cases if c.expect.source_ids)
    raw = golden.model_dump(mode="json")
    raw["expect"]["citations"] = []
    with pytest.raises(ValidationError):
        Scenario.model_validate(raw)
