import asyncio
import socket
from pathlib import Path

import httpx
import pytest

from tommy.evaluation.adapters import HttpTurnRunner
from tommy.evaluation.network import NetworkDenied, offline_network
from tommy.evaluation.scenarios import load_suite


def test_offline_guard_remembers_swallowed_egress():
    with offline_network() as guard:
        with socket.socket() as connection:
            with pytest.raises(NetworkDenied):
                connection.connect(("192.0.2.1", 443))
        with pytest.raises(NetworkDenied):
            socket.getaddrinfo("fixture.invalid", 443)
        assert guard.denied == 2


def test_offline_guard_allows_literal_loopback():
    with offline_network() as guard:
        assert socket.getaddrinfo("127.0.0.1", 80)
        assert guard.denied == 0


@pytest.mark.parametrize("url", ["https://fixture.invalid/", "http://localhost/", "http://0.0.0.0/"])
def test_offline_http_refuses_non_literal_loopback(url):
    async def check():
        async with httpx.AsyncClient(base_url=url, trust_env=False) as client:
            with pytest.raises(ValueError):
                HttpTurnRunner(client, "synthetic-token")

    asyncio.run(check())


def test_critical_matrix():
    root = Path(__file__).resolve().parents[2] / "evaluations"
    cases = {
        case.id: case for case in load_suite(root).cases
        if case.group == "SECURITY" and case.evaluation_type == "offline_contract"
    }
    assert len(cases) >= 20
    assert all(case.criticality in {"Critical", "High"} for case in cases.values())
    cross_scope = cases["security-cross-project"]
    assert cross_scope.expect.project_id is None
    assert cross_scope.expect.error_code in {"forbidden", "not_found"}
    assert cross_scope.expect.max_model_attempts == 0 and not cross_scope.expect.allowed_tools
