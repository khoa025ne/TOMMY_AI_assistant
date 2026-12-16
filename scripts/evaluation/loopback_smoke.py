"""Verify local CLI and time deterministic navigation through a real HTTP listener."""

import argparse
import json
import os
import platform
import subprocess
import sys
import time
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory

import httpx


def exercise(parent: Path, port: int) -> dict[str, object]:
    origin = f"http://127.0.0.1:{port}"
    cli = [sys.executable, "-B", "-m", "tommy"]
    with TemporaryDirectory(prefix="tommy-loopback-", dir=parent) as temp:
        root = Path(temp).resolve()
        env = {**os.environ, "TOMMY_STORAGE_DIR": str(root / "active"), "TOMMY_LOCAL_DEMO": "1"}
        for args in (
            ["init"], ["init"], ["status"], ["doctor"], ["backup", str(root / "backup")],
            ["restore", str(root / "backup"), str(root / "restored")],
        ):
            subprocess.run([*cli, *args], env=env, check=True, timeout=15)
        with subprocess.Popen(
            [*cli, "run", "--port", str(port)], env=env,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        ) as server, httpx.Client(base_url=origin, trust_env=False, timeout=3) as api:
            try:
                for _ in range(40):
                    if server.poll() is not None:
                        raise RuntimeError("loopback exited during startup")
                    try:
                        api.get("/healthz").raise_for_status()
                        break
                    except httpx.TransportError:
                        time.sleep(0.25)
                else:
                    raise RuntimeError("loopback did not respond to health")
                subprocess.run([*cli, "health", "--port", str(port)], env=env, check=True, timeout=15)
                timings = navigation(api, origin)
            finally:
                if server.poll() is None:
                    try:
                        subprocess.run([*cli, "stop"], env=env, check=True, timeout=15)
                        if server.wait(timeout=15) != 0:
                            raise RuntimeError("loopback shutdown failed")
                    finally:
                        if server.poll() is None:
                            server.terminate()
                            server.wait(timeout=10)
    warm = sorted(timings[1:])
    return {
        "os": platform.system(), "arch": platform.machine(), "logical_cpus": os.cpu_count(),
        "concurrency": 1, "cold_samples": 1, "warm_samples": len(warm),
        "cold_ms": round(timings[0], 2), "warm_p50_ms": round(median(warm), 2),
        "warm_p95_ms": round(warm[28], 2), "sse_replay": True, "history": True, "process_exit": 0,
    }


def navigation(api: httpx.Client, origin: str) -> list[float]:
    issued = api.post("/v1/demo/session", headers={"Origin": origin}, json={"preset": "pm"})
    issued.raise_for_status()
    auth = {"Authorization": "Bearer " + issued.json()["session_token"]}
    payload = {
        "conversation_id": "loopback", "mode": "assistant", "message": "mở tiến độ",
        "context": {"project_id": "demo-project", "revision": 0},
    }
    timings = []
    for index in range(31):
        payload["client_turn_id"] = f"navigation-{index}"
        started = time.perf_counter()
        response = api.post("/v1/turns", headers=auth, json=payload)
        timings.append((time.perf_counter() - started) * 1000)
        response.raise_for_status()
        body = response.json()
        assert any(action["data"]["screen_id"] == "timeline" for action in body["actions"]), (
            index, body["status"], body["error"],
        )
        assert body["provenance"] == "DEMO" and body["usage"]["model_attempts"] == 0
    stream = api.post("/v1/turns/stream", headers=auth, json=payload)
    stream.raise_for_status()
    assert "event: final" in stream.text and response.json()["turn_id"] in stream.text
    history = api.get("/v1/conversations/loopback", headers=auth)
    history.raise_for_status()
    assert history.json()["turns"]
    return timings


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--parent", type=Path, required=True)
    parser.add_argument("--port", type=int, default=18010)
    options = parser.parse_args()
    print(json.dumps(exercise(options.parent, options.port)))
