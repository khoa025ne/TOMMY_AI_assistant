"""Capability reporting for offline composition and explicit synthetic fixtures."""

from tommy.contracts.common import ActorContext, Provenance, Role
from tommy.contracts.tools import Capability, CapabilityId, ToolName

DEMO_PROJECT = "demo-project"
_DEMO_ROLES = {"demo-pm": Role.PM, "demo-sup": Role.SUP}


def is_demo_actor(actor: ActorContext | None) -> bool:
    return (
        actor is not None
        and actor.demo
        and _DEMO_ROLES.get(actor.actor_id) == actor.role
        and actor.permitted_project_ids == (DEMO_PROJECT,)
    )


class SourceCapabilities:
    """Static gate. The accompanying source inventory never configures live IO."""

    def __init__(self, *, demo: bool = False, routing_demo: bool = False) -> None:
        self._demo = demo
        self._routing_demo = routing_demo

    def get(self, capability_id: CapabilityId | ToolName, actor: ActorContext | None) -> Capability:
        configured = self._demo and is_demo_actor(actor)
        reason = "live_unverified"
        if capability_id in {CapabilityId.ROUTING, ToolName.GET_DIRECTIONS}:
            configured = configured and self._routing_demo
            reason = "routing_provider_unconfigured"
        elif capability_id == ToolName.CHECK_ACTION_ELIGIBILITY:
            configured = False
            reason = "eligibility_evidence_missing"
        elif capability_id == ToolName.PREPARE_TASK_DRAFT:
            configured = configured and actor is not None and actor.role == Role.PM
            reason = "pm_draft_fixture_required"
        elif capability_id == ToolName.GET_DEFECT_DETAILS:
            configured = configured and actor is not None and actor.role == Role.PM
            reason = "pm_defect_read_required"
        elif capability_id == ToolName.GET_DRONE_MISSIONS:
            configured = configured and actor is not None and actor.role == Role.PM
            reason = "pm_drone_read_required"
        elif capability_id not in {*ToolName, CapabilityId.NAVIGATION, CapabilityId.ROADGUARD}:
            configured = False
            reason = "outside_tools_lane"
        return Capability(
            capability_id=capability_id,
            configured=configured,
            verified=False,
            available=configured,
            provenance=Provenance.DEMO if configured else None,
            reason="demo_fixture" if configured else reason,
        )
