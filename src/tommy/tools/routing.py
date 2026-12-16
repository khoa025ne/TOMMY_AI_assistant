"""Disabled routing and an explicitly authorized synthetic route fixture."""

from dataclasses import dataclass
from hashlib import sha256

from pydantic import TypeAdapter, ValidationError

from tommy.contracts.common import (
    Applicability,
    Coordinate,
    ErrorCode,
    Provenance,
    SourceCitation,
    SourceKind,
    VerifiedContext,
)
from tommy.contracts.tools import OperationStatus, RoutingQuery, RoutingResult, TravelMode

from .authorization import demo_scope, same_context
from .results import Clock, safe_error, utc_now

DEMO_ORIGIN = Coordinate(latitude=0.0, longitude=0.0)
DEMO_DESTINATION = Coordinate(latitude=0.02, longitude=0.03)
_DEMO_ROUTES = {
    (TravelMode.WALK, "shortest"): (5000, 4500),
    (TravelMode.WALK, "fastest"): (5200, 4200),
    (TravelMode.CAR, "shortest"): (5200, 960),
    (TravelMode.CAR, "fastest"): (5800, 720),
}
_QUERY = TypeAdapter(RoutingQuery)


@dataclass(frozen=True)
class VerifiedRouteInput:
    """Server grant for one coordinate pair, mode and preference in the current scope."""

    context: VerifiedContext
    query: RoutingQuery

    def permits(self, query: RoutingQuery, context: VerifiedContext) -> bool:
        return demo_scope(context) and same_context(self.context, context) and self.query == query


def route_failure(query: RoutingQuery, clock: Clock, code: ErrorCode) -> RoutingResult:
    status, error = safe_error(code)
    return RoutingResult(status=status, travel_mode=query.travel_mode, as_of=clock(), error=error)


class DisabledRouting:
    def __init__(self, *, clock: Clock = utc_now) -> None:
        self._clock = clock

    async def route(self, query: RoutingQuery, context: VerifiedContext) -> RoutingResult:
        return route_failure(query, self._clock, ErrorCode.UNCONFIGURED)


class FixtureRouting:
    def __init__(
        self,
        grant: VerifiedRouteInput,
        *,
        demo: bool = False,
        available: bool = True,
        clock: Clock = utc_now,
    ) -> None:
        self._grant = grant
        self._demo = demo
        self._available = available
        self._clock = clock

    async def route(self, query: RoutingQuery, context: VerifiedContext) -> RoutingResult:
        try:
            query = _QUERY.validate_json(query.model_dump_json())
        except ValidationError:
            return route_failure(query, self._clock, ErrorCode.INVALID_REQUEST)
        if not self._demo:
            return route_failure(query, self._clock, ErrorCode.UNCONFIGURED)
        if not self._grant.permits(query, context):
            return route_failure(query, self._clock, ErrorCode.FORBIDDEN)
        metrics = _DEMO_ROUTES.get((query.travel_mode, query.preference))
        if metrics is None or (query.origin, query.destination) != (DEMO_ORIGIN, DEMO_DESTINATION):
            return route_failure(query, self._clock, ErrorCode.UNSUPPORTED)
        if not self._available:
            return route_failure(query, self._clock, ErrorCode.UPSTREAM_UNAVAILABLE)
        now = self._clock()
        namespace = (
            context.actor.actor_id,
            context.actor.session_id,
            context.scope.model_dump_json(),
            query.model_dump_json(),
            now.isoformat(),
        )
        evidence_id = "demo-route-" + sha256("\x00".join(namespace).encode()).hexdigest()[:32]
        return RoutingResult(
            status=OperationStatus.SUCCESS,
            travel_mode=query.travel_mode,
            distance_m=metrics[0],
            eta_s=metrics[1],
            as_of=now,
            provenance=Provenance.DEMO,
            source=SourceCitation(
                source_id=evidence_id,
                version="04-route-fixture-v1",
                locator=f"fixture:{query.travel_mode.value}:{query.preference}",
                timestamp=now,
                kind=SourceKind.FIXTURE,
                applicability=Applicability.UNKNOWN,
            ),
        )
