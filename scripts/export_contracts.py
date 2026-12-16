import argparse
import json
from pathlib import Path
from typing import get_args

from pydantic import TypeAdapter

from tommy.app import create_app
from tommy.contracts import CONTRACT_VERSION, actions, common, http, model, storage, tools, turns
from tommy.evaluation.scenarios import scenario_schema

ROOT = Path(__file__).resolve().parents[1] / "contracts"

EXPORTS = {
    "Action": actions.Action,
    "ToolCall": tools.ToolCall,
    "TurnRequest": turns.TurnRequest,
    "TurnResponse": turns.TurnResponse,
    "StreamEvent": turns.StreamEvent,
    "ErrorEnvelope": common.ErrorEnvelope,
    "ActorContext": common.ActorContext,
    "VerifiedContext": common.VerifiedContext,
    "GuideProgress": turns.GuideProgress,
    "SkillPlan": model.SkillPlan,
    "ToolResult": tools.ToolResult,
    "ModelRequest": model.ModelRequest,
    "ModelResult": model.ModelResult,
    "EmbeddingBatch": model.EmbeddingBatch,
    "RetrievalQuery": model.RetrievalQuery,
    "EvidenceChunk": model.EvidenceChunk,
    "RoutingResult": tools.RoutingResult,
    "TraceEvent": storage.TraceEvent,
    "Capabilities": http.Capabilities,
}


def artifacts():
    for name, kind in EXPORTS.items():
        schema = TypeAdapter(kind).json_schema()
        yield (
            f"schemas/{name}.json",
            {"$schema": "https://json-schema.org/draft/2020-12/schema", **schema},
        )

    spec = create_app().openapi()
    spec["paths"]["/v1/turns/stream"]["post"]["responses"]["200"]["content"] = {
        "text/event-stream": {"schema": {"type": "string"}}
    }
    yield "http.openapi.json", spec
    action_members = get_args(get_args(actions.Action)[0])
    action_names = [
        get_args(member.model_fields["type"].annotation)[0] for member in action_members
    ]
    yield (
        "registry.json",
        {
            "version": CONTRACT_VERSION,
            "tools": list(tools.ToolName),
            "actions": action_names,
            "screens": list(common.ScreenId),
            "elements": list(common.ElementId),
        },
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    drift = []
    outputs = [(ROOT / file, schema) for file, schema in artifacts()]
    outputs.append((ROOT.parent / "evaluations/schema.json", scenario_schema()))
    for path, obj in outputs:
        data = (json.dumps(obj, indent=2, ensure_ascii=False, sort_keys=True) + "\n").encode(
            "utf-8"
        )
        if args.check:
            if not path.is_file() or path.read_bytes() != data:
                drift.append(path.relative_to(ROOT.parent).as_posix())
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
    if drift:
        parser.exit(1, "Schema drift: " + ", ".join(drift) + "\n")
    print(f"Tommy contracts {CONTRACT_VERSION}: {len(EXPORTS)} schemas, OpenAPI, registry.")


if __name__ == "__main__":
    main()
