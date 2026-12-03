"""Exercise the runnable weather example without real network or model weights."""

from __future__ import annotations

import asyncio
import json
import urllib.request
from pathlib import Path
from threading import Event, get_ident

import pytest
import weather
from galadril_inference.common.types import PredictionRequest, PredictionResult


class _Response:
    def __init__(self, value: str) -> None:
        self.payload = value.encode()
        self.closed = False

    def __enter__(self) -> _Response:
        return self

    def __exit__(self, *_exception: object) -> None:
        self.closed = True

    def read(self, size: int = -1) -> bytes:
        return self.payload if size < 0 else self.payload[:size]


@pytest.mark.parametrize(
    "hourly",
    [
        {"temperature_2m": [12.0, None], "time": ["2026-01-01T00:00"]},
        {"temperature_2m": [float("inf")], "time": ["2026-01-01T00:00"]},
    ],
)
def test_weather_rejects_malformed_hourly_response(
    monkeypatch: pytest.MonkeyPatch, hourly: dict[str, object]
) -> None:
    response = _Response(json.dumps({"hourly": hourly}))

    def open_url(
        _request: urllib.request.Request, *, timeout: float = 0.0
    ) -> _Response:
        return response

    monkeypatch.setattr(urllib.request, "urlopen", open_url)
    with pytest.raises(ValueError):
        weather.fetch_weather_data(48.8566, 2.3522)

    assert response.closed


def test_setup_does_not_mark_an_empty_artifact_ready(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    root = tmp_path / "artifacts"
    monkeypatch.setattr(weather, "ARTIFACTS_DIR", root)
    monkeypatch.setattr(
        weather, "MODEL_ARTIFACT_PATH", root / "timesfm_forecast", raising=False
    )

    weather.ensure_artifact_dir()

    assert root.is_dir()
    assert list(root.iterdir()) == []


def test_weather_request_bounds_and_null_observations(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    response = _Response(
        '{"hourly":{"temperature_2m":[13,null],"time":["a","b"]}}'
    )

    def open_url(
        request: urllib.request.Request, *, timeout: float
    ) -> _Response:
        assert request.full_url.startswith("https://api.open-meteo.com/")
        assert timeout > 0
        return response

    monkeypatch.setattr(urllib.request, "urlopen", open_url)

    assert weather.fetch_weather_data(48.8566, 2.3522) == (
        [13.0, None],
        ["a", "b"],
    )
    assert response.closed


def test_forecast_uses_contiguous_hours_and_displays_explicit_bounds(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    forecast_result = PredictionResult(
        "timesfm_forecast",
        "fixture",
        {
            "point_forecast": [10.0] * 24,
            "quantiles": [
                [0.0, 1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0, 12.0]
                for _ in range(24)
            ],
        },
        latency_ms=3.0,
    )
    unloaded = False

    class Engine:
        def __init__(self, *, loader: object) -> None:
            assert loader is not None

        async def load_model(self, name: str) -> None:
            assert name == "timesfm_forecast"

        def predict(self, request: PredictionRequest) -> PredictionResult:
            assert request.features == {"history": [13.0, 14.0], "horizon": 24}
            return forecast_result

        def unload_model(self, name: str) -> None:
            nonlocal unloaded
            assert name == "timesfm_forecast"
            unloaded = True

    def observations(
        _latitude: float, _longitude: float, *, past_days: int
    ) -> tuple[list[float | None], list[str]]:
        assert past_days == 8
        return [14.0, None, 13.0, 14.0, None, *([13.0] * 23)], [
            "2026-01-01T00:00"
        ] * 28

    monkeypatch.setattr(weather, "ARTIFACTS_DIR", tmp_path / "artifacts")
    monkeypatch.setattr(weather, "InferenceEngine", Engine)
    monkeypatch.setattr(weather, "fetch_weather_data", observations)

    asyncio.run(weather.main())

    assert unloaded
    output = capsys.readouterr().out
    assert "N/A" in output
    assert "10.0 [1.0, 12.0]" in output
    assert "Latency: 3.0ms" in output


def test_cancellation_keeps_model_loaded_until_worker_finishes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    started = Event()
    can_finish = Event()
    stopped = Event()
    unloaded = Event()
    event_loop_thread = get_ident()
    model_name = "timesfm_forecast"

    class Engine:
        def __init__(self, *, loader: object) -> None:
            assert loader is not None

        async def load_model(self, name: str) -> None:
            assert name == model_name

        def predict(self, request: PredictionRequest) -> PredictionResult:
            assert request.features["horizon"] == 24
            started.set()
            assert get_ident() != event_loop_thread, (
                "Native prediction must run off the event loop"
            )
            assert can_finish.wait(timeout=2.0)
            stopped.set()
            return PredictionResult(
                model_name,
                "fixture",
                {
                    "point_forecast": [10.0] * 24,
                    "quantiles": [[10.0] * 10 for _ in range(24)],
                },
            )

        def unload_model(self, name: str) -> None:
            assert name == model_name
            assert stopped.is_set()
            unloaded.set()

    def weather_data(
        _latitude: float, _longitude: float, *, past_days: int
    ) -> tuple[list[float | None], list[str]]:
        assert past_days == 8
        return [14.0] * 48, ["2026-01-01T00:00"] * 48

    root = tmp_path / "artifacts"
    monkeypatch.setattr(weather, "ARTIFACTS_DIR", root)
    monkeypatch.setattr(
        weather, "MODEL_ARTIFACT_PATH", root / model_name, raising=False
    )
    monkeypatch.setattr(weather, "InferenceEngine", Engine)
    monkeypatch.setattr(weather, "fetch_weather_data", weather_data)

    async def cancel_after_native_starts() -> None:
        invocation = asyncio.create_task(weather.main())
        try:
            assert await asyncio.to_thread(started.wait, 2.0)
            if invocation.done():
                await invocation
            invocation.cancel()
            await asyncio.sleep(0)
            invocation.cancel()
            await asyncio.sleep(0)
            assert not unloaded.is_set()
        finally:
            can_finish.set()

        with pytest.raises(asyncio.CancelledError):
            await invocation
        assert unloaded.is_set()

    asyncio.run(cancel_after_native_starts())


def test_cancellation_during_load_skips_prediction_and_still_unloads(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    unloaded = Event()
    predicted = Event()

    def weather_data(
        _latitude: float, _longitude: float, *, past_days: int
    ) -> tuple[list[float | None], list[str]]:
        assert past_days == 8
        return [14.0] * 48, ["2026-01-01T00:00"] * 48

    async def cancel_during_load() -> None:
        started = asyncio.Event()
        can_finish = asyncio.Event()

        class Engine:
            def __init__(self, *, loader: object) -> None:
                assert loader is not None

            async def load_model(self, name: str) -> None:
                assert name == "timesfm_forecast"
                started.set()
                await can_finish.wait()

            def predict(self, _request: PredictionRequest) -> PredictionResult:
                predicted.set()
                raise AssertionError(
                    "Cancelled loading must not start a forecast"
                )

            def unload_model(self, name: str) -> None:
                assert name == "timesfm_forecast"
                unloaded.set()

        monkeypatch.setattr(weather, "InferenceEngine", Engine)
        invocation = asyncio.create_task(weather.main())
        try:
            await asyncio.wait_for(started.wait(), timeout=2.0)
            invocation.cancel()
            await asyncio.sleep(0)
            assert not unloaded.is_set()
        finally:
            can_finish.set()

        with pytest.raises(asyncio.CancelledError):
            await invocation
        assert not predicted.is_set()
        assert unloaded.is_set()

    monkeypatch.setattr(weather, "ARTIFACTS_DIR", tmp_path / "artifacts")
    monkeypatch.setattr(weather, "fetch_weather_data", weather_data)
    asyncio.run(cancel_during_load())


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__]))
