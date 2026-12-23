"""Integration check for bounded lifecycle calls against a real Ray cluster."""

from __future__ import annotations

import asyncio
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
    BeginExecution,
    Destroy,
    Error,
    Execute,
    IdentityResult,
    Inspect,
    Load,
    Operation,
    Outcome,
    Pending,
    PollExecution,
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
_REDUCED_DISTRIBUTED_FIXTURE = "--run-reduced-distributed-ray"
_SDK_WAIT_SECONDS = 20
_RETRY_DRAIN_MODEL = "fixture.retry-drain"


class FixtureWorker:
    """A CPU-only scientific fixture with actor-local state."""

    def __init__(self) -> None:
        self._model: str | None = None
        self._instance_id = str(uuid4())
        self._executions = 0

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
        self._executions += 1
        if entrypoint == "slow":
            time.sleep(_SDK_WAIT_SECONDS + 1)
            result["executions"] = self._executions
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
        model, self._model = self._model, None
        if model == _RETRY_DRAIN_MODEL:
            raise RuntimeError("The first drain is unavailable")


def _requests(operations: list[Operation]) -> bytes:
    return b"".join(
        Request(version=1, id=request_id, operation=operation)
        .model_dump_json()
        .encode("utf-8")
        + b"\n"
        for request_id, operation in enumerate(operations)
    )


def _managed_environment() -> dict[str, str]:
    return {
        **os.environ,
        "PYTHONPATH": os.pathsep.join(sys.path),
        "RAY_AUTH_MODE": "token",
        "RAY_AUTH_TOKEN": str(uuid4()),
        "RAY_USAGE_STATS_ENABLED": "0",
        "RAY_ENABLE_UV_RUN_RUNTIME_ENV": "0",
    }


class ManagedPendingTest(unittest.IsolatedAsyncioTestCase):
    async def test_single_slot_call_outlives_sdk_wait_then_drains(self) -> None:
        process = await asyncio.create_subprocess_exec(
            sys.executable,
            str(Path(__file__).resolve()),
            _SINGLE_FIXTURE,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            env=_managed_environment(),
        )
        try:
            async with asyncio.timeout(120):
                await self._exercise(process)
                self.assertEqual(await process.wait(), 0)
        finally:
            if process.returncode is None:
                process.kill()
                await process.wait()

    async def _exercise(self, process: asyncio.subprocess.Process) -> None:
        source, sink = process.stdout, process.stdin
        if source is None or sink is None:
            self.fail("Missing Ray driver pipes")
        sequence = 0

        async def exchange(operation: Operation) -> Outcome:
            nonlocal sequence
            sequence += 1
            request = Request(version=1, id=sequence, operation=operation)
            sink.write(request.model_dump_json().encode() + b"\n")
            await sink.drain()
            reply = Response.model_validate_json(await source.readline())
            self.assertEqual(reply.id, sequence)
            return reply.outcome

        worker = "slow-actor"
        operations: list[Operation] = [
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
            Load(type="load", worker=worker, model="fixture"),
            BeginExecution(
                type="begin_execution",
                worker=worker,
                entrypoint="slow",
                input={},
            ),
        ]
        for operation in operations:
            self.assertEqual(await exchange(operation), Ack())
        poll = PollExecution(type="poll_execution", worker=worker)
        outcome = await exchange(poll)
        self.assertEqual(outcome, Pending())
        while isinstance(outcome, Pending):
            await asyncio.sleep(0.1)
            outcome = await exchange(poll)
        self.assertEqual(
            outcome,
            Result(
                output={
                    "entrypoint": "slow",
                    "model": "fixture",
                    "executions": 1,
                }
            ),
        )
        self.assertEqual(
            await exchange(Destroy(type="destroy", worker=worker)), Ack()
        )
        sink.close()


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

        process = subprocess.run(
            [sys.executable, str(Path(__file__).resolve()), _SINGLE_FIXTURE],
            input=_requests(operations),
            capture_output=True,
            env=_managed_environment(),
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
        load = Load(type="load", worker=worker, model=_RETRY_DRAIN_MODEL)
        peer = StartRecoverable(
            type="start_recoverable",
            worker=str(uuid4()),
            nonce=str(uuid4()),
            profile=start.profile,
            resources=start.resources,
        )
        first, loaded, second = self.exchange(address, [start, load, peer])
        if not isinstance(first, IdentityResult) or not isinstance(
            second, IdentityResult
        ):
            self.fail(
                f"actors did not report identities: {first!r}, {second!r}"
            )
        self.assertEqual(loaded, Ack())
        identity = first.identity
        self.assertNotEqual(second.identity, identity)
        retire_peer = Reconcile(
            type="reconcile",
            worker=peer.worker,
            nonce=peer.nonce,
            identity=second.identity,
        )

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
                [
                    wrong_nonce,
                    inspect,
                    reconcile,
                    retire_peer,
                    reconcile,
                    wrong_generation,
                    reconcile,
                ],
                reduced_capacity=True,
            ),
            [
                Error(code="unavailable"),
                IdentityResult(identity=identity),
                Error(code="termination_unconfirmed"),
                Ack(),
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
        self,
        address: str,
        operations: list[Operation],
        *,
        reduced_capacity: bool = False,
    ) -> list[Outcome]:
        environment = dict(os.environ)
        environment.update(PYTHONPATH=os.pathsep.join(sys.path))
        process = subprocess.run(
            [
                sys.executable,
                str(Path(__file__).resolve()),
                _REDUCED_DISTRIBUTED_FIXTURE
                if reduced_capacity
                else _DISTRIBUTED_FIXTURE,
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
                call_timeout_seconds=_SDK_WAIT_SECONDS,
                max_workers=worker_limit,
            ),
            {"fixture": FixtureWorker},
        )
    elif len(sys.argv) == 3 and sys.argv[1] in (
        _DISTRIBUTED_FIXTURE,
        _REDUCED_DISTRIBUTED_FIXTURE,
    ):
        run_ray_bridge(
            RaySettings(
                mode="distributed",
                address=sys.argv[2],
                call_timeout_seconds=20,
                max_workers=1
                if sys.argv[1] == _REDUCED_DISTRIBUTED_FIXTURE
                else 2,
            ),
            {"fixture": FixtureWorker},
        )
    else:
        unittest.main()
