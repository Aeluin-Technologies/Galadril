"""Integration check for bounded lifecycle calls against a real Ray cluster."""

from __future__ import annotations

import os
import subprocess
import sys
import time
import unittest
from pathlib import Path
from uuid import uuid4

from galadril_execution_adapter.ray_backend import RaySettings, run_ray_bridge
from galadril_execution_adapter.wire import (
    Ack,
    Destroy,
    Error,
    Execute,
    IdentityResult,
    Inspect,
    Load,
    Operation,
    Outcome,
    Reconcile,
    Request,
    Resources,
    Response,
    Result,
    Start,
    StartRecoverable,
    Status,
    StatusResult,
)
from pydantic import JsonValue

_FIXTURE = "--run-managed-ray"
_SINGLE_FIXTURE = "--run-managed-single-ray"
_DISTRIBUTED_FIXTURE = "--run-distributed-ray"


class FixtureWorker:
    """A CPU-only scientific fixture with actor-local state."""

    def __init__(self) -> None:
        self._model: str | None = None
        self._instance_id = str(uuid4())

    def load(self, model: str) -> None:
        self._model = model

    def execute(
        self, entrypoint: str, payload: dict[str, JsonValue]
    ) -> dict[str, JsonValue]:
        result: dict[str, JsonValue] = {
            "entrypoint": entrypoint,
            "model": self._model,
            **payload,
        }
        own = payload.get("barrier_own")
        peer = payload.get("barrier_peer")
        if isinstance(own, str) and isinstance(peer, str):
            Path(own).touch()
            deadline = time.monotonic() + 15
            while not Path(peer).is_file():
                if time.monotonic() >= deadline:
                    raise RuntimeError(
                        "Independent actor did not reach the barrier"
                    )
                time.sleep(0.01)
            result["overlap_observed"] = True

        if payload.get("check_affinity") is True:
            result["instance_id"] = self._instance_id
        return result

    def drain(self) -> None:
        self._model = None


def _requests(operations: list[Operation]) -> bytes:
    return b"".join(
        Request(version=1, id=request_id, operation=operation)
        .model_dump_json()
        .encode("utf-8")
        + b"\n"
        for request_id, operation in enumerate(operations)
    )


class ManagedRayTest(unittest.TestCase):
    def test_scientific_work_and_confirmed_actor_exit(self) -> None:
        operations: list[Operation] = []
        expected: list[Outcome] = []
        for batch, model in enumerate(("model.v1", "model.v2"), start=1):
            worker = f"fixture-{batch}"
            operations.extend(
                (
                    Start(
                        type="start",
                        worker=worker,
                        profile="fixture",
                        resources=Resources(
                            cpu_millis=100,
                            memory_bytes=1024,
                            gpu_millis=0,
                            vram_bytes=0,
                        ),
                    ),
                    Load(type="load", worker=worker, model=model),
                    Execute(
                        type="execute",
                        worker=worker,
                        entrypoint="predict",
                        input={"batch": batch},
                    ),
                    Destroy(type="destroy", worker=worker),
                    Status(type="status", worker=worker),
                )
            )
            expected.extend(
                (
                    Ack(),
                    Ack(),
                    Result(
                        output={
                            "entrypoint": "predict",
                            "model": model,
                            "batch": batch,
                        }
                    ),
                    Ack(),
                    StatusResult(state="absent"),
                )
            )

        environment = dict(os.environ)
        environment.update(
            PYTHONPATH=os.pathsep.join(sys.path),
            RAY_AUTH_MODE="token",
            RAY_AUTH_TOKEN=str(uuid4()),
            RAY_USAGE_STATS_ENABLED="0",
            RAY_ENABLE_UV_RUN_RUNTIME_ENV="0",
        )

        process = subprocess.run(
            [sys.executable, str(Path(__file__).resolve()), _SINGLE_FIXTURE],
            input=_requests(operations),
            capture_output=True,
            env=environment,
            check=False,
            timeout=120,
        )
        self.assertEqual(process.returncode, 0)
        replies = [
            Response.model_validate_json(frame)
            for frame in process.stdout.splitlines()
        ]
        self.assertEqual(
            [reply.id for reply in replies], list(range(len(operations)))
        )
        self.assertEqual([reply.outcome for reply in replies], expected)


class ExternalRayReconciliationTest(unittest.TestCase):
    def test_detached_actor_can_be_retired_after_driver_restart(self) -> None:
        address = os.getenv("VISION_RAY_TEST_ADDRESS")
        if address is None:
            self.skipTest("requires a dedicated external loopback Ray head")

        worker = str(uuid4())
        nonce = str(uuid4())
        start = StartRecoverable(
            type="start_recoverable",
            worker=worker,
            nonce=nonce,
            profile="fixture",
            resources=Resources(
                cpu_millis=100, memory_bytes=1024, gpu_millis=0, vram_bytes=0
            ),
        )
        load = Load(type="load", worker=worker, model="model.v1")
        create = self.exchange(address, [start, load])
        self.assertEqual(len(create), 2)
        identity = next(
            (
                outcome.identity
                for outcome in create
                if isinstance(outcome, IdentityResult)
            ),
            None,
        )
        if identity is None:
            self.fail(f"recoverable actor did not report identity: {create!r}")
        self.assertIn(Ack(), create)

        inspect = Inspect(type="inspect", worker=worker, nonce=nonce)
        wrong_nonce = Inspect(type="inspect", worker=worker, nonce=str(uuid4()))
        reconcile = Reconcile(
            type="reconcile", worker=worker, nonce=nonce, identity=identity
        )
        wrong_generation = Reconcile(
            type="reconcile",
            worker=worker,
            nonce=wrong_nonce.nonce,
            identity=identity,
        )
        self.assertEqual(
            self.exchange(
                address,
                [wrong_nonce, inspect, reconcile, wrong_generation, reconcile],
            ),
            [
                Error(code="unavailable"),
                IdentityResult(identity=identity),
                Ack(),
                Error(code="termination_unconfirmed"),
                Ack(),
            ],
        )
        self.assertEqual(
            self.exchange(address, [reconcile]),
            [Error(code="termination_unconfirmed")],
        )

    def exchange(
        self, address: str, operations: list[Operation]
    ) -> list[Outcome]:
        environment = dict(os.environ)
        environment.update(PYTHONPATH=os.pathsep.join(sys.path))
        process = subprocess.run(
            [
                sys.executable,
                str(Path(__file__).resolve()),
                _DISTRIBUTED_FIXTURE,
                address,
            ],
            input=_requests(operations),
            capture_output=True,
            env=environment,
            check=False,
            timeout=90,
        )
        self.assertEqual(process.returncode, 0)
        return [
            Response.model_validate_json(frame).outcome
            for frame in process.stdout.splitlines()
        ]


if __name__ == "__main__":
    if sys.argv[1:] in ([_FIXTURE], [_SINGLE_FIXTURE]):
        worker_limit = 1 if sys.argv[1:] == [_SINGLE_FIXTURE] else 2
        run_ray_bridge(
            RaySettings(
                mode="managed",
                call_timeout_seconds=20,
                max_workers=worker_limit,
            ),
            {"fixture": FixtureWorker},
        )
    elif len(sys.argv) == 3 and sys.argv[1] == _DISTRIBUTED_FIXTURE:
        run_ray_bridge(
            RaySettings(
                mode="distributed",
                address=sys.argv[2],
                call_timeout_seconds=20,
                max_workers=2,
            ),
            {"fixture": FixtureWorker},
        )
    else:
        unittest.main()
