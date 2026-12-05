"""Contract tests for the owner-directed Ray execution bridge."""

from __future__ import annotations

import io
import unittest

from galadril_execution_adapter.ray_backend import BackendUnavailable, RayBridge
from galadril_execution_adapter.wire import (
    Ack,
    Destroy,
    Error,
    Execute,
    Load,
    Resources,
    Result,
    Start,
    Status,
    StatusResult,
    WireError,
    serve,
)
from galadril_execution_adapter.worker import WorkerFactory
from pydantic import JsonValue

_TEST_RESOURCES = Resources(
    cpu_millis=1000, memory_bytes=1024, gpu_millis=0, vram_bytes=0
)


class FakeActor:
    """Models completed, uncertain, and unavailable physical work."""

    def __init__(self) -> None:
        self.started = True
        self.completed = True
        self.outcome_unknown = False
        self.stopped = False
        self.terminate_calls = 0
        self.models: list[str] = []

    def ready(self) -> bool:
        return self.started

    def load(self, model: str) -> None:
        self.models.append(model)

    def execute(
        self, entrypoint: str, payload: dict[str, JsonValue]
    ) -> dict[str, JsonValue]:
        if self.outcome_unknown:
            raise BackendUnavailable("Unknown operation outcome")
        return {"entrypoint": entrypoint, **payload}

    def terminate(self) -> bool:
        self.terminate_calls += 1
        self.stopped = self.completed
        return self.stopped


class FakeFactory:
    """Captures placement selected by the Rust control plane."""

    def __init__(self) -> None:
        self.actor = FakeActor()
        self.placement: list[Resources] = []

    def start(self, resources: Resources, _factory: WorkerFactory) -> FakeActor:
        self.placement.append(resources)
        return self.actor


class EmptyWorker:
    """Represents an operator-bound worker profile."""

    def load(self, model: str) -> None:
        return None

    def execute(
        self, entrypoint: str, payload: dict[str, JsonValue]
    ) -> dict[str, JsonValue]:
        return payload

    def drain(self) -> None:
        return None


class RayBridgeTest(unittest.TestCase):
    def setUp(self) -> None:
        self.factory = FakeFactory()
        self.bridge = RayBridge(
            self.factory, {"cpu": EmptyWorker}, max_workers=1
        )

    def start(self) -> None:
        self.assertEqual(
            self.bridge.dispatch(
                Start(
                    type="start",
                    worker="w1",
                    profile="cpu",
                    resources=_TEST_RESOURCES,
                )
            ),
            Ack(),
        )

    def test_owner_controls_actor_lifecycle(self) -> None:
        self.start()
        self.assertEqual(self.factory.placement, [_TEST_RESOURCES])
        self.assertEqual(
            self.bridge.dispatch(
                Load(type="load", worker="w1", model="model.v1")
            ),
            Ack(),
        )
        self.assertEqual(
            self.bridge.dispatch(
                Execute(
                    type="execute",
                    worker="w1",
                    entrypoint="predict",
                    input={"batch": 1},
                )
            ),
            Result(output={"entrypoint": "predict", "batch": 1}),
        )
        self.assertEqual(self.factory.actor.models, ["model.v1"])
        self.assertEqual(
            self.bridge.dispatch(Destroy(type="destroy", worker="w1")), Ack()
        )
        self.assertTrue(self.factory.actor.stopped)
        self.assertEqual(
            self.bridge.dispatch(Status(type="status", worker="w1")),
            StatusResult(state="absent"),
        )
        self.assertEqual(
            self.bridge.dispatch(Destroy(type="destroy", worker="w1")), Ack()
        )
        self.assertEqual(self.factory.actor.terminate_calls, 1)

    def test_uncertain_termination_keeps_lease_and_prevents_reuse(self) -> None:
        self.start()
        self.factory.actor.completed = False
        self.assertEqual(
            self.bridge.dispatch(Destroy(type="destroy", worker="w1")),
            Error(code="termination_unconfirmed"),
        )
        self.assertEqual(
            self.bridge.dispatch(Status(type="status", worker="w1")),
            StatusResult(state="unknown"),
        )
        self.assertEqual(
            self.bridge.dispatch(
                Execute(
                    type="execute", worker="w1", entrypoint="predict", input={}
                )
            ),
            Error(code="invalid_state"),
        )
        self.assertEqual(
            self.bridge.dispatch(
                Start(
                    type="start",
                    worker="w2",
                    profile="cpu",
                    resources=_TEST_RESOURCES,
                )
            ),
            Error(code="worker_busy"),
        )
        self.factory.actor.completed = True
        self.assertEqual(
            self.bridge.dispatch(Destroy(type="destroy", worker="w1")), Ack()
        )
        self.assertEqual(self.factory.actor.terminate_calls, 2)

    def test_pending_startup_can_be_rechecked_without_submitting_work(
        self,
    ) -> None:
        self.factory.actor.started = False
        self.assertEqual(
            self.bridge.dispatch(
                Start(
                    type="start",
                    worker="w1",
                    profile="cpu",
                    resources=_TEST_RESOURCES,
                )
            ),
            Error(code="unavailable"),
        )
        self.assertEqual(
            self.bridge.dispatch(Status(type="status", worker="w1")),
            StatusResult(state="unknown"),
        )
        self.factory.actor.started = True
        self.assertEqual(
            self.bridge.dispatch(Status(type="status", worker="w1")),
            StatusResult(state="ready"),
        )

    def test_confirmed_stop_history_is_bounded_and_eviction_returns_unknown(
        self,
    ) -> None:
        self.start()
        self.assertEqual(
            self.bridge.dispatch(Destroy(type="destroy", worker="w1")), Ack()
        )
        self.assertEqual(
            self.bridge.dispatch(
                Start(
                    type="start",
                    worker="w2",
                    profile="cpu",
                    resources=_TEST_RESOURCES,
                )
            ),
            Ack(),
        )
        self.assertEqual(
            self.bridge.dispatch(Destroy(type="destroy", worker="w2")), Ack()
        )
        self.assertEqual(
            self.bridge.dispatch(Status(type="status", worker="w1")),
            StatusResult(state="unknown"),
        )
        self.assertEqual(
            self.bridge.dispatch(Status(type="status", worker="w2")),
            StatusResult(state="absent"),
        )

    def test_lost_execution_outcome_quarantines_even_when_actor_is_reachable(
        self,
    ) -> None:
        self.start()
        self.factory.actor.outcome_unknown = True
        invocation = Execute(
            type="execute", worker="w1", entrypoint="predict", input={}
        )
        self.assertEqual(
            self.bridge.dispatch(invocation), Error(code="unavailable")
        )
        self.factory.actor.outcome_unknown = False
        self.assertEqual(
            self.bridge.dispatch(Status(type="status", worker="w1")),
            StatusResult(state="unknown"),
        )
        self.assertEqual(
            self.bridge.dispatch(invocation), Error(code="invalid_state")
        )
        self.assertEqual(
            self.bridge.dispatch(Destroy(type="destroy", worker="w1")), Ack()
        )

    def test_unknown_profile_and_vram_do_not_start_actors(self) -> None:
        self.assertEqual(
            self.bridge.dispatch(
                Start(
                    type="start",
                    worker="w1",
                    profile="untrusted/module",
                    resources=_TEST_RESOURCES,
                )
            ),
            Error(code="unknown_profile"),
        )
        self.assertEqual(
            self.bridge.dispatch(
                Start(
                    type="start",
                    worker="w1",
                    profile="cpu",
                    resources=Resources(
                        cpu_millis=1000,
                        memory_bytes=1024,
                        gpu_millis=1000,
                        vram_bytes=1024,
                    ),
                )
            ),
            Error(code="invalid_request"),
        )
        self.assertEqual(self.factory.placement, [])
        self.assertEqual(
            self.bridge.dispatch(Status(type="status", worker="w1")),
            StatusResult(state="unknown"),
        )


class WireTest(unittest.TestCase):
    def test_unknown_fields_are_rejected_without_desynchronizing_valid_frames(
        self,
    ) -> None:
        source = io.BytesIO(
            b'{"version":1,"id":2,"operation":{"type":"status","worker":"w1","module":"x"}}\n'
            b'{"version":1,"id":3,"operation":{"type":"status","worker":"w1"}}\n'
        )
        sink = io.BytesIO()
        serve(source, sink, lambda _: StatusResult(state="unknown"))
        self.assertEqual(
            sink.getvalue(),
            b'{"version":1,"id":2,"outcome":{"type":"error","code":"invalid_request"}}\n'
            b'{"version":1,"id":3,"outcome":{"type":"status","state":"unknown"}}\n',
        )

    def test_wire_version_requires_an_integer_one(self) -> None:
        for version in (b"true", b"1.0", b"2"):
            frame = (
                b'{"version":'
                + version
                + b',"id":7,"operation":{"type":"status","worker":"w1"}}\n'
            )
            with self.subTest(version=version):
                with self.assertRaises(WireError):
                    serve(io.BytesIO(frame), io.BytesIO(), lambda _: Ack())

    def test_unframed_or_unrecognizable_request_closes_the_session(
        self,
    ) -> None:
        for frame in (b"{}", b"{}\n", b"a" * 100 + b"\n"):
            with self.subTest(frame=frame):
                with self.assertRaises(WireError):
                    serve(
                        io.BytesIO(frame),
                        io.BytesIO(),
                        lambda _: Ack(),
                        max_frame_bytes=32,
                    )


if __name__ == "__main__":
    unittest.main()
