from datetime import UTC, datetime

import pytest

from tommy.contracts.common import ActorContext, Role, Scope, VerifiedContext
from tommy.contracts.model import BudgetDecision, BudgetLimits

NOW = datetime(2026, 12, 16, 8, tzinfo=UTC)


class Budget:
    limits = BudgetLimits()
    cancelled = False

    def __init__(self, allowed=True):
        self.allowed = allowed
        self.calls = []

    async def reserve_tool(self, call_id):
        self.calls.append(call_id)
        return BudgetDecision(allowed=self.allowed, reason="test")


@pytest.fixture
def context():
    return VerifiedContext(
        actor=ActorContext(
            actor_id="demo-pm",
            display_name="PM Demo",
            role=Role.PM,
            permitted_project_ids=("demo-project",),
            session_id="demo-session",
            demo=True,
        ),
        scope=Scope(conversation_id="demo-conversation", project_id="demo-project", revision=3),
        verified_at=NOW,
    )
