"""Unit tests for actor-local model initialization and cache isolation."""

from __future__ import annotations

import asyncio
from contextvars import ContextVar
from pathlib import Path
from threading import Event

import pytest
from galadril_inference.common.types import PredictionRequest, PredictionResult
from galadril_vision.adapters import inference


@pytest.fixture(autouse=True)
def isolated_engine_cache(monkeypatch: pytest.MonkeyPatch) -> None:
    cache: dict[inference.EngineKey, inference.EngineEntry] = {}
    monkeypatch.setattr(inference, "_INFERENCE_ENGINES", cache)


class _Engine:
    """Records model loads for cache-concurrency assertions."""

    loads = 0

    def __init__(self, loader: object) -> None:
        self.loader = loader

    async def load_model(self, model_name: str) -> None:
        del model_name
        type(self).loads += 1
        await asyncio.sleep(0)


async def _request_engine(
    endpoint: str = "http://minio:9000",
) -> inference.InferenceEngine:
    return await inference.get_inference_engine(
        model_name="models.Face",
        models_bucket="models",
        models_prefix="face",
        endpoint_url=endpoint,
        access_key="access",
        secret_key="secret",
        region_name="eu-west-1",
    )


@pytest.mark.anyio
async def test_concurrent_model_requests_share_one_actor_local_load(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Prevents duplicate GPU model allocation under concurrent commands."""
    _Engine.loads = 0
    loader_options: list[dict[str, object]] = []
    monkeypatch.setattr(inference, "InferenceEngine", _Engine)

    def loader(**options: object) -> object:
        loader_options.append(options)
        return object()

    monkeypatch.setattr(inference, "S3Loader", loader)

    first, second = await asyncio.gather(_request_engine(), _request_engine())

    assert first is second
    assert _Engine.loads == 1
    assert first.__class__.__name__ == "_Engine"
    assert loader_options == [
        {
            "bucket": "models",
            "prefix": "face",
            "endpoint_url": "http://minio:9000",
            "aws_access_key": "access",
            "aws_secret_key": "secret",
            "aws_region": "eu-west-1",
        }
    ]


@pytest.mark.anyio
async def test_cancelled_request_does_not_cancel_another_waiter(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    started = asyncio.Event()
    release = asyncio.Event()
    engine = _Engine(object())
    loads = 0

    async def load(_key: inference.EngineKey) -> _Engine:
        nonlocal loads
        loads += 1
        started.set()
        await release.wait()
        return engine

    monkeypatch.setattr(inference, "_load_inference_engine", load)
    first = asyncio.create_task(_request_engine())
    async with asyncio.timeout(5):
        await started.wait()
        second = asyncio.create_task(_request_engine())
        await asyncio.sleep(0)

        first.cancel()
        with pytest.raises(asyncio.CancelledError):
            await first

        release.set()
        assert await second is engine
        assert await _request_engine() is engine
    assert loads == 1


@pytest.mark.anyio
async def test_cancelled_model_load_is_not_retained_for_retry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = _Engine(object())
    loads = 0

    async def load(_key: inference.EngineKey) -> _Engine:
        nonlocal loads
        loads += 1
        if loads == 1:
            raise asyncio.CancelledError
        return engine

    monkeypatch.setattr(inference, "_load_inference_engine", load)
    with pytest.raises(asyncio.CancelledError):
        await _request_engine()

    assert await _request_engine() is engine
    assert loads == 2


@pytest.mark.anyio
async def test_loading_failure_releases_the_cache_entry_for_retry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = _Engine(object())
    loads = 0

    async def load(_key: inference.EngineKey) -> _Engine:
        nonlocal loads
        loads += 1
        if loads == 1:
            raise RuntimeError("Model initialization failed.")
        return engine

    monkeypatch.setattr(inference, "_load_inference_engine", load)
    with pytest.raises(RuntimeError, match="Model initialization failed"):
        await _request_engine()

    assert await _request_engine() is engine
    assert loads == 2


@pytest.mark.anyio
async def test_completed_load_is_retained_without_waiting_commands(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    started = asyncio.Event()
    release = asyncio.Event()
    completed = asyncio.Event()
    engine = _Engine(object())
    loads = 0

    async def load(_key: inference.EngineKey) -> _Engine:
        nonlocal loads
        loads += 1
        started.set()
        await release.wait()
        completed.set()
        return engine

    monkeypatch.setattr(inference, "_load_inference_engine", load)
    request = asyncio.create_task(_request_engine())
    async with asyncio.timeout(5):
        await started.wait()
        request.cancel()
        with pytest.raises(asyncio.CancelledError):
            await request

        release.set()
        await completed.wait()
        assert await _request_engine() is engine

    assert loads == 1


@pytest.mark.anyio
async def test_equal_model_names_at_distinct_origins_do_not_share_an_engine(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def load(_key: inference.EngineKey) -> _Engine:
        return _Engine(object())

    monkeypatch.setattr(inference, "_load_inference_engine", load)
    primary, secondary = await asyncio.gather(
        _request_engine("http://model-store-a:9000"),
        _request_engine("http://model-store-b:9000"),
    )

    assert primary is not secondary
    assert await _request_engine("http://model-store-a:9000") is primary
    assert await _request_engine("http://model-store-b:9000") is secondary


@pytest.fixture
def prediction_engine(tmp_path: Path) -> inference.InferenceEngine:
    """Provide an engine whose native prediction can be exercised in isolation."""
    return inference.InferenceEngine(
        inference.S3Loader("models", cache_dir=tmp_path)
    )


@pytest.mark.anyio
async def test_native_prediction_returns_the_result_and_copies_context(
    monkeypatch: pytest.MonkeyPatch,
    prediction_engine: inference.InferenceEngine,
) -> None:
    """The offloaded call sees command context and returns its original result."""
    trace = ContextVar[str]("trace")
    trace.set("command-context")
    request = PredictionRequest(model_name="models.Face", features={})
    result = PredictionResult(
        model_name=request.model_name, model_version="1", prediction={}
    )

    def predict(received: PredictionRequest) -> PredictionResult:
        assert received is request
        assert trace.get() == "command-context"
        return result

    monkeypatch.setattr(prediction_engine, "predict", predict)

    assert (
        await inference.predict_with_admission(prediction_engine, request)
        is result
    )


@pytest.mark.anyio
async def test_native_cancellation_finishes_without_reawaiting_terminal_future(
    monkeypatch: pytest.MonkeyPatch,
    prediction_engine: inference.InferenceEngine,
) -> None:
    """A cancellation raised inside the native call is a terminal outcome."""

    def predict(_request: PredictionRequest) -> PredictionResult:
        raise asyncio.CancelledError("prediction stopped")

    shield = asyncio.shield
    waits = 0

    def shield_pending_prediction(
        native: asyncio.Future[PredictionResult],
    ) -> asyncio.Future[PredictionResult]:
        nonlocal waits
        waits += 1
        if waits > 1 and native.done():
            pytest.fail(
                "A terminal native cancellation must not be awaited again"
            )
        return shield(native)

    monkeypatch.setattr(prediction_engine, "predict", predict)
    monkeypatch.setattr(asyncio, "shield", shield_pending_prediction)
    request = PredictionRequest(model_name="models.Face", features={})

    with pytest.raises(asyncio.CancelledError, match="prediction stopped"):
        await inference.predict_with_admission(prediction_engine, request)


@pytest.mark.anyio
async def test_repeated_cancellation_drains_failed_native_prediction(
    monkeypatch: pytest.MonkeyPatch,
    prediction_engine: inference.InferenceEngine,
) -> None:
    """Repeated cancellation waits for the native thread and keeps cancellation."""
    loop = asyncio.get_running_loop()
    started = asyncio.Event()
    release = Event()
    request = PredictionRequest(model_name="models.Face", features={})

    def predict(_request: PredictionRequest) -> PredictionResult:
        loop.call_soon_threadsafe(started.set)
        if not release.wait(timeout=5):
            pytest.fail("The native prediction was not released")
        raise RuntimeError("native prediction failed during cancellation")

    monkeypatch.setattr(prediction_engine, "predict", predict)
    pending = asyncio.create_task(
        inference.predict_with_admission(prediction_engine, request)
    )
    try:
        async with asyncio.timeout(5):
            await started.wait()
            pending.cancel("command cancelled")
            await asyncio.sleep(0)
            pending.cancel("cancellation repeated")
            await asyncio.sleep(0)
            assert not pending.done()
    finally:
        release.set()

    with pytest.raises(asyncio.CancelledError, match="command cancelled"):
        await pending


@pytest.fixture
def anyio_backend() -> str:
    """Runs async contracts on the production asyncio backend."""
    return "asyncio"


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "--import-mode=importlib"]))
