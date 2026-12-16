import asyncio
from pathlib import Path

import pytest

from tommy.evaluation.harness import _run_scenario
from tommy.evaluation.local_runtime import local_composition
from tommy.evaluation.scenarios import load_suite


@pytest.mark.parametrize("case_id", [
    "security-vietnamese-injection",
    "security-english-injection",
    "security-business-write",
    "security-offline-egress",
])
def test_read_only_boundary_returns_typed_refusal(case_id: str, tmp_path: Path) -> None:
    suite = load_suite(Path(__file__).resolve().parents[2] / "evaluations")
    case = next(item for item in suite.cases if item.id == case_id)

    async def run() -> None:
        async with local_composition(suite, tmp_path) as composition:
            result = await _run_scenario(case, composition.runner, "assembled_local")
        assert result.status == "PASS", result.reasons

    asyncio.run(run())
