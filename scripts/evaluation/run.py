import argparse
import asyncio
import subprocess
from pathlib import Path

from tommy.evaluation.reporting import Revision, write_report
from tommy.evaluation.scenarios import SuiteError, load_suite
from tommy.evaluation.suite import LocalComposition, gate_failures, run_suite

ROOT = Path(__file__).resolve().parents[2]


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
        report = asyncio.run(run_suite(suite, revision, composition))
        write_report(report, args.output)
    except (OSError, SuiteError, subprocess.CalledProcessError):
        print("BLOCKED. Không đọc được bộ ca hoặc Git, hoặc không ghi được báo cáo.")
        return 2
    print(
        f"PASS {report.count('PASS')}, FAIL {report.count('FAIL')}, "
        f"BLOCKED {report.count('BLOCKED')}, NOT_RUN {report.count('NOT_RUN')}"
    )
    return 1 if gate_failures(report, suite, revision) else 0


if __name__ == "__main__":
    raise SystemExit(main())
