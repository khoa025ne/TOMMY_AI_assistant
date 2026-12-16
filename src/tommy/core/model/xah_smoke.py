"""User-run XAH smoke command. Startup and dry runs never resolve credentials."""

import argparse
import asyncio
import json
import os
from collections.abc import Sequence
from dataclasses import asdict
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

from .xah import CAP_VND, ENDPOINT, MODEL, SmokeResult, VerifiedTerms, XahSmoke

_CREDENTIAL_ENV = "TOMMY_XAH_API_KEY"


def _terms(args: argparse.Namespace) -> VerifiedTerms | None:
    if not args.attest_verified_terms or not all(
        (
            args.max_call_vnd,
            args.price_ref,
            args.retention_ref,
            args.capability_ref,
            args.valid_until,
        )
    ):
        return None
    try:
        return VerifiedTerms(
            max_call_vnd=Decimal(args.max_call_vnd),
            price_reference=args.price_ref,
            retention_reference=args.retention_ref,
            capability_reference=args.capability_ref,
            valid_until=datetime.fromisoformat(args.valid_until),
        )
    except (InvalidOperation, ValueError):
        return None


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="XAH smoke cục bộ với một prompt synthetic cố định."
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="Mặc định. Kiểm tra giá và ngân sách.")
    mode.add_argument("--execute", action="store_true", help="Cho phép tối đa một lượt gọi XAH.")
    parser.add_argument(
        "--consent-xah", action="store_true", help="Đồng ý phát sinh phí cho lượt này."
    )
    parser.add_argument("--dry-run-id", help="Mã một lần từ dry-run, có hiệu lực tối đa 30 phút.")
    parser.add_argument(
        "--attest-verified-terms",
        action="store_true",
        help="Xác nhận đã kiểm chứng giá tối đa, chính sách lưu dữ liệu và khả năng giới hạn đầu ra.",
    )
    parser.add_argument(
        "--max-call-vnd", help="Cận trên VND đã kiểm chứng gồm mọi phí cho lượt cố định."
    )
    parser.add_argument("--price-ref", help="Mã tham chiếu giá đã kiểm chứng.")
    parser.add_argument(
        "--retention-ref", help="Mã tham chiếu chính sách lưu dữ liệu đã kiểm chứng."
    )
    parser.add_argument(
        "--capability-ref", help="Mã tham chiếu text nonstream và max_tokens đã kiểm chứng."
    )
    parser.add_argument(
        "--valid-until", help="Hạn hiệu lực của các bằng chứng, ISO 8601 có múi giờ."
    )
    return parser


def _run(args: argparse.Namespace) -> SmokeResult:
    local_data = Path(os.environ.get("LOCALAPPDATA", ""))
    if not local_data.is_absolute():
        return SmokeResult("blocked", "ledger_unavailable")
    smoke = XahSmoke(local_data / "TommyAI" / "storage" / "xah-smoke.db")
    terms = _terms(args)
    if args.execute:
        return asyncio.run(
            smoke.execute(
                terms,
                enabled=True,
                consent=args.consent_xah,
                dry_run_id=args.dry_run_id,
                credential_resolver=lambda: os.environ.get(_CREDENTIAL_ENV),
            )
        )
    return smoke.prepare(terms)


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    result = _run(args)
    report = {"endpoint": ENDPOINT, "model": MODEL, "cap_vnd": str(CAP_VND), **asdict(result)}
    print(json.dumps(report, ensure_ascii=True, default=str))
    return int(args.execute and result.status != "completed")


if __name__ == "__main__":
    raise SystemExit(main())
