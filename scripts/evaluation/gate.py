import argparse
import subprocess
from pathlib import Path

from tommy.evaluation.reporting import Revision, RunReport
from tommy.evaluation.scenarios import load_suite
from tommy.evaluation.suite import gate_failures

ROOT = Path(__file__).resolve().parents[2]


def main() -> int:
    parser = argparse.ArgumentParser(description="Kiểm gate trên báo cáo đánh giá Tommy.")
    parser.add_argument("report", type=Path)
    args = parser.parse_args()
    try:
        report = RunReport.model_validate_json(args.report.read_bytes())
        failures = gate_failures(report, load_suite(ROOT / "evaluations"), Revision.collect(ROOT))
    except (OSError, ValueError, subprocess.CalledProcessError):
        print("BLOCKED. Báo cáo, bộ ca hoặc revision không hợp lệ.")
        return 2
    if failures:
        print("BLOCKED. " + ", ".join(failures))
        return 1
    print("PASS. Đủ chứng cứ hợp đồng offline trên composition 07.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
