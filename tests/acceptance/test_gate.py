import asyncio
import xml.etree.ElementTree as ET
from pathlib import Path

from tommy.contracts.http import Health
from tommy.evaluation.metrics import Benchmark, RetrievalSample, retrieval_metrics
from tommy.evaluation.reporting import Revision, write_report
from tommy.evaluation.scenarios import load_suite
from tommy.evaluation.suite import LocalComposition, _offline_pass, gate_failures, run_suite

ROOT = Path(__file__).resolve().parents[2] / "evaluations"


def test_repro_metrics():
    report = Benchmark.from_timings([7, 8, 9, 10, 45], phase="warm", concurrency=2)
    assert report.sample_count == 5 and report.p95_ms >= report.p50_ms
    assert report.p50_ms == 9 and report.p95_ms == 45
    metric = retrieval_metrics(
        [RetrievalSample(("a", "b", "c"), ("c", "a", "x"), ("a", "x", "a")),
         RetrievalSample((), ("y",), ("y",))],
        k=2,
    )
    assert metric.relevant == 3 and metric.retrieved_relevant == 2
    assert metric.precision == 1 / 3
    assert metric.recall == 2 / 3
    empty = retrieval_metrics([], k=2)
    assert empty.precision is None and empty.recall is None


def test_gate_rejects_missing_runner_and_incomplete_inventory(tmp_path):
    suite = load_suite(ROOT)
    revision = Revision(base="a" * 40, head="b" * 40, dirty=False)
    report = asyncio.run(run_suite(suite, revision))
    assert report.count("PASS") == 0
    assert report.count("BLOCKED") >= 100 and report.count("NOT_RUN") > 0
    assert "required_offline" in gate_failures(report, suite, revision)
    truncated = report.model_copy(update={"cases": report.cases[1:]})
    assert "case_inventory" in gate_failures(truncated, suite, revision)
    write_report(report, tmp_path / "report")
    junit = ET.parse(tmp_path / "report" / "junit.xml").getroot()
    assert int(junit.attrib["errors"]) == report.count("BLOCKED")
    assert int(junit.attrib["skipped"]) == report.count("NOT_RUN")
    assert "runner_missing" in (tmp_path / "report" / "report.txt").read_text(encoding="utf-8")


def test_setup_provides_no_assembled_evidence():
    suite = load_suite(ROOT)

    async def health():
        return Health(status="ok", stage="setup")

    async def runner(_):
        raise AssertionError("Setup cannot execute scenario runners")

    report = asyncio.run(run_suite(
        suite, Revision(base="a" * 40, head="b" * 40, dirty=False),
        LocalComposition(health, runner),
    ))
    assert report.category == "uncomposed"
    assert report.count("FAIL") == 0 and report.count("BLOCKED") == 100


def test_gate_independently_rejects_impossible_result():
    from tommy.evaluation.harness import CaseResult

    suite = load_suite(ROOT)
    case = next(case for case in suite.cases if case.id == "guide-pm-welcome")
    impossible = CaseResult(
        id=case.id, evaluation_type="offline_contract", scope="assembled_local", status="PASS",
        observed_model_attempts=999, observed_paid_calls=0, observed_trace_events=1,
    )
    assert not _offline_pass(impossible, case)
