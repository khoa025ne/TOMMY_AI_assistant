import hashlib
import re
import subprocess
import xml.etree.ElementTree as ET
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field

from tommy.contracts import CONTRACT_VERSION
from tommy.contracts.common import Count, UTCDateTime, WireModel

from .harness import CaseResult, Status

Sha = Annotated[str, Field(pattern=r"^[a-f0-9]{40}$", strict=True)]
Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$", strict=True)]
BASELINE = "tommy-local-baseline-v1"


class Revision(WireModel):
    base: Sha
    head: Sha
    dirty: bool = Field(strict=True)
    tracked_delta: Digest | None = None

    @classmethod
    def collect(cls, root: Path) -> "Revision":
        def git(*args: str) -> bytes:
            return subprocess.check_output(
                ["git", "--no-optional-locks", "-c", f"safe.directory={root.resolve().as_posix()}", *args],
                cwd=root, stderr=subprocess.DEVNULL,
            )

        status = git("status", "--porcelain", "-z")
        tracked_delta = None
        if status and not any(record.startswith(b"?? ") for record in status.split(b"\0")):
            tracked_delta = hashlib.sha256(git(
                "diff", "--binary", "--no-ext-diff", "--no-textconv", "HEAD", "--"
            )).hexdigest()
        return cls(
            base=git("rev-parse", f"{BASELINE}^{{commit}}").decode().strip(),
            head=git("rev-parse", "HEAD").decode().strip(),
            dirty=bool(status), tracked_delta=tracked_delta,
        )


class RunReport(WireModel):
    version: Literal["1.0.0"] = "1.0.0"
    contract_version: str = Field(default=CONTRACT_VERSION, pattern=rf"^{re.escape(CONTRACT_VERSION)}$")
    executed_at: UTCDateTime = Field(default_factory=lambda: datetime.now(UTC))
    revision: Revision
    suite_digest: Digest
    category: Literal["uncomposed", "assembled_local"]
    preflight_denied_network_attempts: Count = 0
    cases: tuple[CaseResult, ...]

    def count(self, status: Status) -> int:
        return sum(case.status == status for case in self.cases)


def write_report(report: RunReport, output: Path) -> None:
    output.mkdir(parents=True, exist_ok=False)
    (output / "report.json").write_text(report.model_dump_json(indent=2) + "\n", encoding="utf-8")
    statuses: tuple[Status, ...] = ("PASS", "FAIL", "BLOCKED", "DEFERRED_BY_SCOPE", "NOT_RUN")
    summary = [
        "Báo cáo đánh giá RoadGuard Tommy",
        f"Phiên bản báo cáo {report.version}, hợp đồng {report.contract_version}",
        f"Base {report.revision.base}, HEAD {report.revision.head}",
        f"Worktree có thay đổi {report.revision.dirty}",
        f"SHA-256 diff tracked {report.revision.tracked_delta or '—'}",
        f"SHA-256 bộ ca {report.suite_digest}",
        f"Môi trường {report.category}",
        f"Outbound bị chặn khi kiểm composition {report.preflight_denied_network_attempts}",
        "Kết quả " + ", ".join(f"{status} {report.count(status)}" for status in statuses),
        "",
    ]
    xml = ET.Element("testsuite", {
        "name": "tommy-evaluation", "tests": str(len(report.cases)),
        "failures": str(report.count("FAIL")), "errors": str(report.count("BLOCKED")),
        "skipped": str(report.count("NOT_RUN") + report.count("DEFERRED_BY_SCOPE")),
    })
    for case in report.cases:
        reasons = ", ".join(case.reasons)
        summary.append(f"{case.id} {case.evaluation_type} {case.status} {reasons}".rstrip())
        elem = ET.SubElement(xml, "testcase", {"name": case.id, "classname": case.evaluation_type})
        tag = {"FAIL": "failure", "BLOCKED": "error", "NOT_RUN": "skipped",
               "DEFERRED_BY_SCOPE": "skipped"}.get(case.status)
        if tag:
            ET.SubElement(elem, tag, {"message": reasons})
    (output / "report.txt").write_text("\n".join(summary) + "\n", encoding="utf-8")
    ET.indent(xml)
    ET.ElementTree(xml).write(output / "junit.xml", encoding="utf-8", xml_declaration=True)
