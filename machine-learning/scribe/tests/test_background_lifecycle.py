"""Exercise background generation ownership through its HTTP ports."""

import asyncio
import sys
from collections.abc import AsyncGenerator
from typing import Literal

import httpx
import pytest
from fastapi import FastAPI
from galadril_scribe import background
from galadril_scribe.background import execute, install_generations
from galadril_scribe.contracts import (
    Chunk,
    GenerationRequest,
    ModelConfig,
    RunRequest,
    Settings,
)
from pydantic import BaseModel, SecretStr
from pydantic_ai.models.test import TestModel
from scribe_fixture_runtime import FixtureRuntime as Runtime


class Callback(BaseModel):
    generationId: str
    sequence: int
    kind: Literal["heartbeat", "content", "activity", "completed", "failed"]
    content: str


def settings() -> Settings:
    return Settings(
        gateway_tools_url="http://gateway/internal/chat/tools",
        models={
            "local": ModelConfig(model="local", base_url="http://model/v1")
        },
        default_model="local",
    )


def generation() -> GenerationRequest:
    return GenerationRequest(
        id="a" * 32, prompt="Find evidence", capability=SecretStr("b" * 64)
    )


@pytest.mark.parametrize("interruption", ["single", "retry", "disconnect"])
def test_cancel_joins_the_stream_owner_when_a_callback_is_blocked(
    interruption: Literal["single", "retry", "disconnect"],
) -> None:
    async def scenario() -> None:
        callback_started = asyncio.Event()
        callback_cancelled = asyncio.Event()
        closing_started = asyncio.Event()
        allow_close = asyncio.Event()
        cleanup_interrupted = asyncio.Event()
        closed = asyncio.Event()
        opened_in: asyncio.Task[object] | None = None
        closed_in: asyncio.Task[object] | None = None
        attempted: list[tuple[int, str]] = []

        class PausedRuntime(Runtime):
            __slots__ = ()

            async def stream(
                self, request: RunRequest
            ) -> AsyncGenerator[Chunk]:
                nonlocal opened_in, closed_in
                opened_in = asyncio.current_task()
                try:
                    yield Chunk(kind="content", content="A partial result")
                    yield Chunk(kind="activity", content="next")
                    pytest.fail(
                        "Generation advanced after its callback blocked"
                    )
                finally:
                    closed_in = asyncio.current_task()
                    closing_started.set()
                    try:
                        await allow_close.wait()
                    except asyncio.CancelledError:
                        cleanup_interrupted.set()
                        raise
                    finally:
                        closed.set()

        async def gateway(incoming: httpx.Request) -> httpx.Response:
            callback = Callback.model_validate_json(incoming.content)
            attempted.append((callback.sequence, callback.kind))
            if callback.kind == "content":
                callback_started.set()
                try:
                    await asyncio.Event().wait()
                finally:
                    callback_cancelled.set()
            return httpx.Response(200)

        request = generation()
        capability = request.capability.get_secret_value()
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(gateway)
        ) as client:
            runtime = PausedRuntime(
                settings(), client, model=TestModel(call_tools=[])
            )
            app = FastAPI()
            install_generations(app, runtime)
            async with httpx.AsyncClient(
                base_url="http://scribe", transport=httpx.ASGITransport(app=app)
            ) as api:
                payload = request.model_dump(mode="json") | {
                    "capability": capability
                }
                admitted = await api.post("/generations", json=payload)
                assert admitted.status_code == 202

                async def cancel() -> httpx.Response:
                    return await api.post(
                        f"/generations/{request.id}/cancel",
                        headers={"Authorization": f"Bearer {capability}"},
                    )

                async with asyncio.timeout(5):
                    await callback_started.wait()
                    cancellations = [asyncio.create_task(cancel())]
                    try:
                        await closing_started.wait()
                        job_was_retained = request.id in runtime.jobs
                        capacity_was_retained = runtime.active == 1
                        if interruption == "single":
                            replay = await api.post(
                                "/generations", json=payload
                            )
                            assert replay.status_code == 202
                            assert replay.content == admitted.content
                            conflicting = await api.post(
                                "/generations",
                                json=payload | {"capability": "c" * 64},
                            )
                            assert conflicting.status_code == 409
                            waiting = await api.post(
                                "/generations",
                                json=payload | {"id": "d" * 32},
                            )
                            assert waiting.status_code == 429
                        if interruption == "disconnect":
                            first = cancellations.pop()
                            first.cancel()
                            with pytest.raises(asyncio.CancelledError):
                                await first
                        if interruption != "single":
                            cancellations.append(asyncio.create_task(cancel()))
                            # The in-process HTTP request reaches the job wait.
                            await asyncio.sleep(0)
                        acknowledged_early = any(
                            cancellation.done()
                            for cancellation in cancellations
                        )
                    finally:
                        allow_close.set()
                        responses = await asyncio.gather(*cancellations)
                    await closed.wait()
                assert all(
                    response.status_code == 200 for response in responses
                )
                assert not cleanup_interrupted.is_set()
                assert callback_cancelled.is_set()
                assert closed_in is opened_in
                assert job_was_retained and capacity_was_retained
                assert not acknowledged_early
                assert runtime.active == 0
                assert request.id not in runtime.jobs
                assert request.id not in runtime.progress
                assert attempted == [(0, "heartbeat"), (1, "content")]

    asyncio.run(scenario())


def test_plugin_authorization_does_not_race_the_initial_heartbeat() -> None:
    """A slow GOL projection must finish before the next renewal can begin."""

    class Timeouts(BaseModel):
        read: float

    async def scenario() -> None:
        calls: list[tuple[str, float]] = []

        class ProducingRuntime(Runtime):
            __slots__ = ()

            async def stream(
                self, request: RunRequest
            ) -> AsyncGenerator[Chunk]:
                yield Chunk(kind="completed")

        async def gateway(incoming: httpx.Request) -> httpx.Response:
            event = Callback.model_validate_json(incoming.content)
            budget = Timeouts.model_validate(incoming.extensions.get("timeout"))
            calls.append((event.kind, budget.read))
            if len(calls) == 1:
                await asyncio.sleep(2.2)
            return httpx.Response(200)

        async with httpx.AsyncClient(
            transport=httpx.MockTransport(gateway)
        ) as client:
            runtime = ProducingRuntime(
                settings(), client, model=TestModel(call_tools=[])
            )
            projected = GenerationRequest(
                id="a" * 32,
                prompt="Find evidence",
                capability=SecretStr("b" * 64),
                plugin_root="fd824a34-6879-4cca-9af0-290d97f4d707",
            )
            await execute(runtime, projected)
            await background.deliver(runtime, generation(), 0, "heartbeat")
        assert calls == [
            ("heartbeat", 30),
            ("completed", 30),
            ("heartbeat", 10),
        ]

    asyncio.run(scenario())


def test_callback_retry_replays_the_same_cursor_before_advancing() -> None:
    async def scenario() -> None:
        attempted: list[Callback] = []
        request = generation()

        class ProducingRuntime(Runtime):
            __slots__ = ()

            async def stream(
                self, request: RunRequest
            ) -> AsyncGenerator[Chunk]:
                yield Chunk(kind="content", content="one")
                yield Chunk(kind="content", content=" two")
                yield Chunk(kind="activity", content="searching")
                yield Chunk(kind="content", content="three")
                yield Chunk(kind="completed")

        async def gateway(incoming: httpx.Request) -> httpx.Response:
            assert incoming.url.path == "/internal/chat/events"
            assert incoming.headers["authorization"] == (
                f"Bearer {request.capability.get_secret_value()}"
            )
            callback = Callback.model_validate_json(incoming.content)
            assert callback.generationId == request.id
            attempted.append(callback)
            if len(attempted) == 2:
                # Simulate an acknowledgement lost after the callback was accepted.
                raise httpx.ReadError(
                    "test lost acknowledgement", request=incoming
                )
            return httpx.Response(200)

        async with httpx.AsyncClient(
            transport=httpx.MockTransport(gateway)
        ) as client:
            runtime = ProducingRuntime(
                settings(), client, model=TestModel(call_tools=[])
            )
            async with asyncio.timeout(5):
                await execute(runtime, request)
        assert [
            (event.sequence, event.kind, event.content) for event in attempted
        ] == [
            (0, "heartbeat", ""),
            (1, "content", "one two"),
            (1, "content", "one two"),
            (2, "activity", "searching"),
            (3, "content", "three"),
            (4, "completed", ""),
        ]

    asyncio.run(scenario())


@pytest.mark.parametrize(
    ("failing_kind", "expected_phase", "attempts"),
    [
        ("heartbeat", "heartbeat", [(0, "heartbeat"), (1, "failed")]),
        (None, "model", [(0, "heartbeat"), (1, "failed")]),
        (
            "activity",
            "callback",
            [(0, "heartbeat"), (1, "activity"), (1, "failed")],
        ),
        (
            "content",
            "callback",
            [(0, "heartbeat"), (1, "content"), (1, "failed")],
        ),
        (
            "completed",
            "settlement",
            [
                (0, "heartbeat"),
                (1, "activity"),
                (2, "completed"),
                (2, "failed"),
            ],
        ),
    ],
)
def test_failure_phase_does_not_change_the_callback_cursor(
    monkeypatch: pytest.MonkeyPatch,
    failing_kind: str | None,
    expected_phase: str,
    attempts: list[tuple[int, str]],
) -> None:
    """Retain the original failed event cursor and expose only a bounded phase."""
    failures: list[dict[str, object]] = []

    class FailureLog:
        def warning(self, event: str, **fields: object) -> None:
            if event == "scribe.background.failed":
                failures.append(fields)

    monkeypatch.setattr(background, "logger", FailureLog())

    async def scenario() -> None:
        attempted: list[tuple[int, str]] = []

        class ProducingRuntime(Runtime):
            __slots__ = ()

            async def stream(
                self, request: RunRequest
            ) -> AsyncGenerator[Chunk]:
                if failing_kind is None:
                    raise RuntimeError("private model exception text")
                if failing_kind == "content":
                    yield Chunk(kind="content", content="private content")
                else:
                    yield Chunk(kind="activity", content="private activity")
                yield Chunk(kind="completed")

        async def gateway(incoming: httpx.Request) -> httpx.Response:
            callback = Callback.model_validate_json(incoming.content)
            attempted.append((callback.sequence, callback.kind))
            return httpx.Response(403 if callback.kind == failing_kind else 200)

        request = generation()
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(gateway)
        ) as client:
            runtime = ProducingRuntime(
                settings(), client, model=TestModel(call_tools=[])
            )
            async with asyncio.timeout(5):
                await execute(runtime, request)

        assert attempted == attempts
        assert request.id not in runtime.progress
        assert failures == [{"phase": expected_phase}]

    asyncio.run(scenario())


if __name__ == "__main__":
    sys.exit(pytest.main([__file__]))
