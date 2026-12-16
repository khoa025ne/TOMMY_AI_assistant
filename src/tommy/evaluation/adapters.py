from collections.abc import Awaitable, Callable

import httpx

from tommy.contracts.common import ActorContext
from tommy.contracts.http import Health
from tommy.contracts.ports import TurnOrchestrator
from tommy.contracts.turns import TurnRequest

from .harness import Exchange, MissingObservation, Observation, Signals
from .scenarios import Scenario

SignalReader = Callable[[TurnRequest], Signals]
Probe = Callable[[Scenario], Awaitable[Observation]]


class PortTurnRunner:
    def __init__(
        self, orchestrator: TurnOrchestrator, signals: SignalReader,
        probes: dict[str, Probe] | None = None,
    ) -> None:
        self._orchestrator = orchestrator
        self._signals = signals
        self._probes = probes or {}

    async def __call__(self, case: Scenario) -> Observation:
        if case.probe is not None:
            probe = self._probes.get(case.probe)
            if probe is None:
                raise MissingObservation
            return await probe(case)
        exchanges = []
        for turn in case.turns:
            response = await self._orchestrator.run(turn, case.actor)
            exchanges.append(Exchange(response, self._signals(turn)))
        return Observation(tuple(exchanges))


class HttpTurnRunner:
    def __init__(
        self, client: httpx.AsyncClient, token: str,
        signals: SignalReader = lambda _: Signals(),
        probes: dict[str, Probe] | None = None,
        actor: ActorContext | None = None,
    ) -> None:
        origin = client.base_url
        if (origin.scheme != "http" or origin.host not in {"127.0.0.1", "::1"}
                or origin.userinfo or origin.path != "/" or origin.query or origin.fragment
                or getattr(client, "_trust_env", True)):
            raise ValueError("offline evaluation requires an HTTP loopback client with trust_env=False")
        self._client = client
        self._token = token
        self._signals = signals
        self._probes = probes or {}
        self._actor = actor

    async def health(self) -> Health:
        response = await self._client.get("/healthz", follow_redirects=False)
        response.raise_for_status()
        return Health.model_validate_json(response.content)

    async def __call__(self, case: Scenario) -> Observation:
        if case.probe is not None:
            probe = self._probes.get(case.probe)
            if probe is None:
                raise MissingObservation
            return await probe(case)
        if self._actor != case.actor:
            raise MissingObservation
        exchanges = []
        for turn in case.turns:
            response = await self._client.post(
                "/v1/turns",
                json=turn.model_dump(mode="json"),
                headers={"Authorization": f"Bearer {self._token}"},
                follow_redirects=False,
            )
            exchanges.append(Exchange(response.content, self._signals(turn), response.status_code))
        return Observation(tuple(exchanges))
