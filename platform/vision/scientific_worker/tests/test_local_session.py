"""Contract checks for a process-owned local worker session."""

from __future__ import annotations

from io import BytesIO

import pytest
from galadril_execution_adapter.wire import (
    Ack,
    Destroy,
    Error,
    Execute,
    Load,
    Resources,
    Response,
    Start,
    Status,
    StatusResult,
    serve,
)
from galadril_scientific_worker.local import LocalWorkerSession
from pydantic import JsonValue

_WORKER = "generation-1"
_PROFILE = "scientific-profile"
_RESOURCES = Resources(
    cpu_millis=1000, memory_bytes=1024, gpu_millis=0, vram_bytes=0
)


class _Worker:
    def __init__(self) -> None:
        self.model: str | None = None
        self.fail_drain = False
        self.drained = False

    def load(self, model: str) -> None:
        self.model = model

    def execute(
        self, entrypoint: str, payload: dict[str, JsonValue]
    ) -> dict[str, JsonValue]:
        assert self.model is not None
        assert not self.drained
        return {"entrypoint": entrypoint, **payload}

    def drain(self) -> None:
        if self.fail_drain:
            raise TimeoutError("Native call is still draining")
        self.drained = True


def test_full_session_frames_one_generation() -> None:
    worker = _Worker()
    session = LocalWorkerSession({_PROFILE: lambda: worker})
    source = BytesIO(
        b"""{"version":1,"id":1,"operation":{"type":"start","worker":"generation-1","profile":"scientific-profile","resources":{"cpu_millis":1000,"memory_bytes":1024,"gpu_millis":0,"vram_bytes":0}}}
{"version":1,"id":2,"operation":{"type":"load","worker":"generation-1","model":"model-1"}}
{"version":1,"id":3,"operation":{"type":"execute","worker":"generation-1","entrypoint":"fixture","input":{"x":1}}}
{"version":1,"id":4,"operation":{"type":"destroy","worker":"generation-1"}}
{"version":1,"id":5,"operation":{"type":"status","worker":"generation-1"}}
"""
    )
    sink = BytesIO()

    serve(source, sink, session.dispatch)

    responses = [
        Response.model_validate_json(line)
        for line in sink.getvalue().splitlines()
    ]
    assert [response.id for response in responses] == [1, 2, 3, 4, 5]
    assert [response.outcome.type for response in responses] == [
        "ack",
        "ack",
        "result",
        "ack",
        "status",
    ]
    assert responses[2].outcome.model_dump() == {
        "type": "result",
        "output": {"entrypoint": "fixture", "x": 1},
    }
    assert responses[4].outcome == StatusResult(state="absent")
    assert worker.drained
    new_generation = Start(
        type="start",
        worker="generation-2",
        profile=_PROFILE,
        resources=_RESOURCES,
    )
    assert session.dispatch(new_generation) == Error(code="invalid_state")


def test_failed_drain_keeps_work_unavailable_until_cessation() -> None:
    worker = _Worker()
    session = LocalWorkerSession({_PROFILE: lambda: worker})
    start = Start(
        type="start", worker=_WORKER, profile=_PROFILE, resources=_RESOURCES
    )
    assert session.dispatch(start) == Ack()
    assert (
        session.dispatch(Load(type="load", worker=_WORKER, model="model"))
        == Ack()
    )

    worker.fail_drain = True
    assert session.dispatch(Destroy(type="destroy", worker=_WORKER)) == Error(
        code="termination_unconfirmed"
    )
    assert session.dispatch(
        Status(type="status", worker=_WORKER)
    ) == StatusResult(state="unknown")
    execute = Execute(
        type="execute", worker=_WORKER, entrypoint="fixture", input={}
    )
    assert session.dispatch(execute) == Error(code="invalid_state")

    worker.fail_drain = False
    assert session.dispatch(Destroy(type="destroy", worker=_WORKER)) == Ack()
    assert session.dispatch(
        Status(type="status", worker="another")
    ) == StatusResult(state="unknown")
    assert worker.drained


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__]))
