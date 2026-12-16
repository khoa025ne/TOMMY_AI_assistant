import argparse
import asyncio
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from tommy.evaluation.local_runtime import local_composition
from tommy.evaluation.network import offline_network
from tommy.evaluation.reporting import Revision, RunReport, write_report
from tommy.evaluation.scenarios import Suite, SuiteError, load_suite
from tommy.evaluation.suite import LocalComposition, gate_failures, run_suite

ROOT = Path(__file__).resolve().parents[2]


async def assembled(suite: Suite, revision: Revision, parent: Path) -> RunReport:
    with TemporaryDirectory(prefix="tommy-eval-db-", dir=parent) as storage, offline_network() as network:
        local_storage = Path(storage).resolve()

        async def health():
            async with local_composition(suite, local_storage / "preflight") as composition:
                return await composition.health()

        async def run_case(case):
            # The golden inventory reuses session IDs with different actor grants.
            async with local_composition(suite, local_storage / case.id) as composition:
                return await composition.runner(case)

        report = await run_suite(suite, revision, LocalComposition(health, run_case))
        return report.model_copy(update={"preflight_denied_network_attempts": network.denied})


def main(argv: list[str] | None = None, *, composition: LocalComposition | None = None) -> int:
    parser = argparse.ArgumentParser(description="Đánh giá hợp đồng Tommy cục bộ.")
    parser.add_argument("command", choices=["run"])
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--offline", action="store_true", help="Mặc định, chỉ đánh giá cục bộ.")
    mode.add_argument("--live", action="store_true", help="Dành cho giai đoạn phê duyệt riêng.")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    if args.live:
        print("Live đang NOT_RUN. Cần phê duyệt riêng ở lane 08.")
        return 2
    if args.output is None:
        parser.error("--output cần thư mục mới cho báo cáo")
    try:
        suite = load_suite(ROOT / "evaluations")
        revision = Revision.collect(ROOT)
        report = asyncio.run(
            run_suite(suite, revision, composition) if composition else assembled(suite, revision, args.output.parent)
        )
        write_report(report, args.output)
    except (OSError, SuiteError, subprocess.CalledProcessError):
        print("BLOCKED. Không đọc được bộ ca hoặc Git, hoặc không ghi được báo cáo.")
        return 2
    print(
        f"PASS {report.count('PASS')}, FAIL {report.count('FAIL')}, "
        f"BLOCKED {report.count('BLOCKED')}, DEFERRED_BY_SCOPE {report.count('DEFERRED_BY_SCOPE')}, "
        f"NOT_RUN {report.count('NOT_RUN')}"
    )
    return 1 if gate_failures(report, suite, revision) else 0


if __name__ == "__main__":
    raise SystemExit(main())
