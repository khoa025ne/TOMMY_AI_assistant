from datetime import UTC, datetime

from tommy.contracts.common import (
    Applicability,
    EntityRef,
    EntityType,
    Fact,
    Provenance,
    Scope,
    SourceCitation,
    SourceKind,
)
from tommy.contracts.tools import (
    FieldArgs,
    FieldResultsCall,
    ListArgs,
    OperationStatus,
    ProjectTimelineCall,
    ReadPage,
    ReadRecord,
    ToolName,
    ToolResult,
)
from tommy.core.orchestrator.grounding import safe_tool_result
from tommy.tools.projections import explicit_entity

NOW = datetime(2026, 12, 16, tzinfo=UTC)
EVIDENCE_ID = "demo-read-" + "a" * 32


def _projected_result(call, facts, records):
    source = SourceCitation(
        source_id=EVIDENCE_ID,
        version="04-demo-v1",
        locator=f"fixture:{call.name}",
        kind=SourceKind.FIXTURE,
        timestamp=NOW,
        applicability=Applicability.UNKNOWN,
        project_id="demo-project",
        entity=explicit_entity(call),
    )
    return ToolResult(
        call_id=call.call_id,
        name=ToolName(call.name),
        status=OperationStatus.SUCCESS,
        scope=Scope(conversation_id="demo-one", project_id="demo-project", revision=3),
        provenance=Provenance.DEMO,
        as_of=NOW,
        sources=(source,),
        evidence_ids=(EVIDENCE_ID,),
        facts=facts,
        page=ReadPage(records=records, complete=True),
    )


def _record(identifier, status):
    return ReadRecord(
        entity=EntityRef(entity_type=EntityType.FIELD_TASK, entity_id=identifier),
        label="Việc hiện trường DEMO",
        status_code=status,
        evidence_id=EVIDENCE_ID,
        project_id="demo-project",
    )


def test_tool_grounding_binds_demo_status_to_projected_page_and_source():
    call = FieldResultsCall(
        name="get_field_results",
        call_id="demo-one",
        context_revision=3,
        arguments=FieldArgs(task_id="demo-field-a"),
    )
    record = _record("demo-field-a", "demo_open")
    fact = Fact(
        fact_id="record_status",
        label="Trạng thái DEMO",
        unit="status",
        value="demo_open",
        state="known",
        evidence_id=EVIDENCE_ID,
    )
    result = _projected_result(call, (fact,), (record,))

    def accepted(candidate):
        return safe_tool_result(candidate, call, provenance=Provenance.DEMO, now=NOW)

    assert accepted(result)
    for changes in (
        {"evidence_ids": ("unbound-evidence",)},
        {
            "page": result.page.model_copy(
                update={"records": (_record("demo-field-a", "demo_closed"),)}
            )
        },
        {"facts": (fact.model_copy(update={"value": "trạng thái bất kỳ"}),)},
        {"page": result.page.model_copy(update={"records": (
            record.model_copy(update={"project_id": "other-project"}),
        )})},
        {"facts": (fact.model_copy(update={"evidence_id": "other-source"}),)},
        {"sources": (result.sources[0].model_copy(update={"locator": "fixture:other"}),)},
    ):
        assert not accepted(result.model_copy(update=changes))
    assert not safe_tool_result(
        result.model_copy(update={"provenance": Provenance.VERIFIED}),
        call,
        provenance=Provenance.VERIFIED,
        now=NOW,
    )


def test_tool_grounding_accepts_only_dependencies_between_projected_records():
    call = ProjectTimelineCall(
        name="get_project_timeline", call_id="demo-one", context_revision=3, arguments=ListArgs()
    )
    fact = Fact(
        fact_id="dependency_1",
        label="Hồ sơ phụ thuộc vào",
        unit="text",
        value="field_task/demo-field-a → field_task/demo-field-b",
        state="known",
        evidence_id=EVIDENCE_ID,
    )
    records = (_record("demo-field-a", "demo_open"), _record("demo-field-b", "demo_closed"))
    result = _projected_result(call, (fact,), records)
    assert safe_tool_result(result, call, provenance=Provenance.DEMO, now=NOW)
    outside = fact.model_copy(update={"value": "field_task/demo-field-a → field_task/demo-field-z"})
    assert not safe_tool_result(
        result.model_copy(update={"facts": (outside,)}), call, provenance=Provenance.DEMO, now=NOW
    )
