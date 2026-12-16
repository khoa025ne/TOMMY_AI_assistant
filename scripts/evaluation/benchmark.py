import argparse
import asyncio
import json
import subprocess
from pathlib import Path

from tommy.contracts import CONTRACT_VERSION
from tommy.contracts.turns import TurnRequest, TurnResponse
from tommy.evaluation.metrics import Benchmark, BenchmarkEnvironment, benchmark_turns
from tommy.evaluation.network import offline_network
from tommy.evaluation.reporting import Revision

ROOT = Path(__file__).resolve().parents[2]


async def smoke(samples: int) -> tuple[Benchmark, ...]:
    fixture = ROOT / "contracts" / "fixtures"
    request = (fixture / "turn-request.json").read_bytes()
    response = (fixture / "turn-response.json").read_bytes()

    async def validate_turn(_: int) -> None:
        await asyncio.sleep(0)
        TurnRequest.model_validate_json(request)
        TurnResponse.model_validate_json(response)

    with offline_network() as audit:
        cold = await benchmark_turns(validate_turn, phase="cold", sample_count=1, concurrency=1)
        await validate_turn(0)
        warm_serial = await benchmark_turns(
            validate_turn, phase="warm", sample_count=samples, concurrency=1
        )
        warm_concurrent = await benchmark_turns(
            validate_turn, phase="warm", sample_count=samples, concurrency=4
        )
    if audit.denied:
        raise ValueError("unexpected outbound attempt")
    return cold, warm_serial, warm_concurrent


def main() -> int:
    parser = argparse.ArgumentParser(description="Đo overhead kiểm hợp đồng fixture cục bộ.")
    parser.add_argument("--samples", type=int, default=100)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.samples < 4:
        parser.error("--samples cần ít nhất 4 lượt để đo đồng thời")
    try:
        result = {
            "contract_version": CONTRACT_VERSION,
            "revision": Revision.collect(ROOT).model_dump(mode="json"),
            "hardware": BenchmarkEnvironment.current().model_dump(mode="json"),
            "fixture": "contracts/fixtures/turn-request.json + turn-response.json",
            "category": "fixture_contract_validation",
            "rag_corpus_size": 0,
            "rag_quality": "NOT_RUN",
            "assembled_local": "NOT_RUN",
            "live_model": "NOT_RUN",
            "measurements": [row.model_dump(mode="json") for row in asyncio.run(smoke(args.samples))],
        }
        with args.output.open("x", encoding="utf-8") as report:
            json.dump(result, report, indent=2)
            report.write("\n")
    except (OSError, ValueError, subprocess.CalledProcessError):
        print("BLOCKED. Không đo được fixture hoặc không ghi được báo cáo.")
        return 2
    print("Đã đo overhead xác thực fixture. Service ghép, RAG và model live vẫn NOT_RUN.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
