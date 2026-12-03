"""Forecast the last available day of hourly temperatures in Paris."""

from __future__ import annotations

import asyncio
import sys
import urllib.request
from pathlib import Path
from types import TracebackType
from typing import Annotated, Protocol, runtime_checkable

from galadril_inference import InferenceEngine, PredictionRequest
from galadril_inference.common.exceptions import GaladrilInferenceError
from galadril_inference.common.types import PredictionResult
from galadril_inference.storage.local import LocalLoader
from pydantic import BaseModel, ConfigDict, Field, FiniteFloat, ValidationError

EXAMPLES_DIR = Path(__file__).parent.resolve()
ARTIFACTS_DIR = EXAMPLES_DIR / "artifacts"
_MODEL_NAME = "timesfm_forecast"
_HORIZON = 24
_RESPONSE_LIMIT = 256 * 1024
_REQUEST_TIMEOUT_SECONDS = 10

type _Timestamp = Annotated[str, Field(min_length=1)]
type _QuantileRow = Annotated[list[FiniteFloat], Field(min_length=10)]


class _HourlyWeather(BaseModel):
    model_config = ConfigDict(strict=True)

    temperature_2m: list[FiniteFloat | None]
    time: list[_Timestamp]


class _WeatherResponse(BaseModel):
    model_config = ConfigDict(strict=True)

    hourly: _HourlyWeather


class _Forecast(BaseModel):
    model_config = ConfigDict(strict=True)

    point_forecast: Annotated[
        list[FiniteFloat], Field(min_length=_HORIZON, max_length=_HORIZON)
    ]
    quantiles: Annotated[
        list[_QuantileRow], Field(min_length=_HORIZON, max_length=_HORIZON)
    ]


@runtime_checkable
class _HttpResponse(Protocol):
    def __enter__(self) -> _HttpResponse: ...

    def __exit__(
        self,
        _type: type[BaseException] | None,
        _error: BaseException | None,
        _traceback: TracebackType | None,
        /,
    ) -> object: ...

    def read(self, size: int, /) -> bytes: ...


class _HttpClient(Protocol):
    def urlopen(
        self, request: urllib.request.Request, /, *, timeout: float
    ) -> object: ...


def _read_payload(
    client: _HttpClient, request: urllib.request.Request
) -> bytes:
    """Own and close the HTTP response before parsing its bounded body."""
    opened = client.urlopen(request, timeout=_REQUEST_TIMEOUT_SECONDS)
    if not isinstance(opened, _HttpResponse):
        raise TypeError("Weather request did not return a readable response.")
    with opened as response:
        payload = response.read(_RESPONSE_LIMIT + 1)
    if len(payload) > _RESPONSE_LIMIT:
        raise ValueError("Weather response exceeded its byte limit.")
    return payload


def ensure_artifact_dir() -> None:
    """Create the storage root and let the engine resolve the model version."""
    ARTIFACTS_DIR.mkdir(parents=True, exist_ok=True)


def fetch_weather_data(
    lat: float, lon: float, past_days: int = 8
) -> tuple[list[float | None], list[str]]:
    """Read paired Open-Meteo hours and preserve missing temperature values.

    Raises:
        OSError: The remote request failed or exceeded its I/O timeout.
        ValueError: The response is too large or does not contain paired hours.
    """
    url = (
        "https://api.open-meteo.com/v1/forecast?"
        f"latitude={lat}&longitude={lon}&"
        f"past_days={past_days}&forecast_days=0&"
        "hourly=temperature_2m"
    )
    request = urllib.request.Request(
        url, headers={"User-Agent": "Galadril-Inference/1.0"}
    )
    payload = _read_payload(urllib.request, request)

    try:
        hourly = _WeatherResponse.model_validate_json(payload).hourly
    except ValidationError:
        raise ValueError("Weather response has invalid hourly data.") from None
    if len(hourly.temperature_2m) != len(hourly.time):
        raise ValueError(
            "Weather response must pair every temperature with an hour."
        )
    return hourly.temperature_2m, hourly.time


async def _forecast(
    engine: InferenceEngine,
    request: PredictionRequest,
    cancellation_requested: asyncio.Event,
) -> PredictionResult:
    """Own loading, native prediction, and cleanup in one async job."""
    await engine.load_model(request.model_name)
    try:
        if cancellation_requested.is_set():
            raise asyncio.CancelledError
        return await asyncio.to_thread(engine.predict, request)
    finally:
        prior_error = sys.exception()
        try:
            await asyncio.to_thread(engine.unload_model, request.model_name)
        except Exception as cleanup_error:
            if prior_error is None:
                raise
            prior_error.add_note(
                f"Forecast model cleanup also failed: {type(cleanup_error).__name__}."
            )


async def _predict_owned(
    engine: InferenceEngine, request: PredictionRequest
) -> PredictionResult:
    """Drain the forecast job before propagating caller cancellation."""
    cancellation_requested = asyncio.Event()
    work = asyncio.create_task(
        _forecast(engine, request, cancellation_requested)
    )
    try:
        return await asyncio.shield(work)
    except asyncio.CancelledError as cancellation:
        cancellation_requested.set()
        while not work.done():
            try:
                await asyncio.wait((work,))
            except asyncio.CancelledError:
                continue
        if not work.cancelled() and (error := work.exception()) is not None:
            cancellation.add_note(
                f"Forecast also failed: {type(error).__name__}."
            )
        raise


def _recent_history(temperatures: list[float | None]) -> list[float]:
    """Use only the contiguous hour sequence before the held-out day."""
    history: list[float] = []
    for value in reversed(temperatures[:-_HORIZON]):
        if value is None:
            break
        history.append(value)
    if not history:
        raise ValueError(
            "At least one recorded hour before the held-out day is required."
        )
    history.reverse()
    return history


def _print_forecast(
    result: PredictionResult, held_out: list[float | None], hours: list[str]
) -> None:
    """Display actual temperatures and the model's explicit quantile interval."""
    try:
        forecast = _Forecast.model_validate(result.prediction)
    except ValidationError:
        raise ValueError(
            "TimesFM did not return a valid 24-hour forecast."
        ) from None

    print("\nComparison: Forecast vs Actual (Paris, last available day)")
    print(f"{'Time':<20} | {'Actual':<10} | Forecast [p10, p90]")
    print("-" * 60)
    values = zip(
        held_out,
        hours,
        forecast.point_forecast,
        forecast.quantiles,
        strict=True,
    )
    for index, (actual, hour, point, quantiles) in enumerate(values):
        if index % 3:
            continue
        label = "N/A" if actual is None else f"{actual:.1f}°C"
        print(
            f"{hour.replace('T', ' '):<20} | {label:<10} | "
            f"{point:.1f} [{quantiles[1]:.1f}, {quantiles[9]:.1f}] °C"
        )
    print(f"Latency: {result.latency_ms:.1f}ms")


async def main() -> None:
    """Fetch history and compare a forecast to the final twenty-four hours."""
    await asyncio.to_thread(ensure_artifact_dir)
    latitude, longitude = 48.8566, 2.3522
    print(
        f"Fetching hourly weather data for Paris ({latitude}, {longitude})..."
    )
    temperatures, hours = await asyncio.to_thread(
        fetch_weather_data, latitude, longitude, past_days=8
    )
    history = _recent_history(temperatures)

    engine = InferenceEngine(loader=LocalLoader(ARTIFACTS_DIR))
    print(
        f"Forecasting {_HORIZON} hours from {len(history)} aligned observations..."
    )
    request = PredictionRequest(
        model_name=_MODEL_NAME,
        features={"history": history, "horizon": _HORIZON},
    )
    result = await _predict_owned(engine, request)
    _print_forecast(result, temperatures[-_HORIZON:], hours[-_HORIZON:])


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (OSError, ValueError, RuntimeError, GaladrilInferenceError) as error:
        print(f"Weather example failed: {error}", file=sys.stderr)
        raise SystemExit(1) from None
