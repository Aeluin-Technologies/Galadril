"""Actor-local inference engine initialization without dataframe runtimes."""

from __future__ import annotations

import asyncio
import time
from contextvars import copy_context
from dataclasses import dataclass, field
from functools import partial

from galadril_inference.common.types import PredictionRequest, PredictionResult
from galadril_inference.core.engine import InferenceEngine
from galadril_inference.storage.s3 import S3Loader
from structlog.stdlib import get_logger

logger = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class EngineKey:
    """Identify one model and storage context within an actor process."""

    model_name: str
    bucket: str
    prefix: str
    endpoint_url: str | None
    access_key: str | None = field(repr=False)
    secret_key: str | None = field(repr=False)
    region: str


type EngineEntry = InferenceEngine | asyncio.Task[InferenceEngine]
_INFERENCE_ENGINES: dict[EngineKey, EngineEntry] = {}


async def predict_with_admission(
    engine: InferenceEngine, request: PredictionRequest
) -> PredictionResult:
    """Retain actor admission until native execution ends, even on cancellation."""
    loop = asyncio.get_running_loop()
    invoke = partial(copy_context().run, engine.predict)
    native = loop.run_in_executor(None, invoke, request)

    try:
        return await asyncio.shield(native)
    except asyncio.CancelledError:
        while not native.cancelled():
            try:
                await asyncio.shield(native)
                break
            except asyncio.CancelledError:
                continue
            except Exception as error:
                logger.warning(
                    "ray_actor_cancelled_prediction_failed",
                    model=request.model_name,
                    error_type=type(error).__name__,
                )
                break

        raise


async def get_inference_engine(
    *,
    model_name: str,
    models_bucket: str,
    models_prefix: str,
    endpoint_url: str | None,
    access_key: str | None,
    secret_key: str | None,
    region_name: str,
) -> InferenceEngine:
    """Return the actor's shared engine without linking callers' cancellation."""
    key = EngineKey(
        model_name=model_name,
        bucket=models_bucket,
        prefix=models_prefix,
        endpoint_url=endpoint_url,
        access_key=access_key,
        secret_key=secret_key,
        region=region_name,
    )
    cached = _INFERENCE_ENGINES.get(key)
    if cached is None:
        task = asyncio.create_task(
            _load_inference_engine(
                model_name=model_name,
                models_bucket=models_bucket,
                models_prefix=models_prefix,
                endpoint_url=endpoint_url,
                access_key=access_key,
                secret_key=secret_key,
                region_name=region_name,
            ),
            name=f"load-model:{model_name}",
        )
        _INFERENCE_ENGINES[key] = task
        task.add_done_callback(partial(_complete_model_load, key))
        cached = task

    if isinstance(cached, asyncio.Task):
        return await asyncio.shield(cached)
    return cached


def _complete_model_load(
    key: EngineKey, task: asyncio.Future[InferenceEngine]
) -> None:
    """Settle the cache entry even if every waiting command was cancelled."""
    if task.cancelled():
        logger.debug("ray_actor_model_load_cancelled", model=key.model_name)
    else:
        error = task.exception()
        if error is None:
            if _INFERENCE_ENGINES.get(key) is task:
                _INFERENCE_ENGINES[key] = task.result()
            return
        logger.warning(
            "ray_actor_model_load_failed",
            model=key.model_name,
            error_type=type(error).__name__,
        )

    if _INFERENCE_ENGINES.get(key) is task:
        del _INFERENCE_ENGINES[key]


async def _load_inference_engine(
    *,
    model_name: str,
    models_bucket: str,
    models_prefix: str,
    endpoint_url: str | None,
    access_key: str | None,
    secret_key: str | None,
    region_name: str,
) -> InferenceEngine:
    """Creates an engine and resolves its model artifact asynchronously."""
    started_at = time.perf_counter()
    loader = S3Loader(
        bucket=models_bucket,
        prefix=models_prefix,
        endpoint_url=endpoint_url,
        aws_access_key=access_key,
        aws_secret_key=secret_key,
        aws_region=region_name,
    )
    engine = InferenceEngine(loader=loader)
    await engine.load_model(model_name)
    logger.info(
        "ray_actor_model_loaded",
        model=model_name,
        duration_seconds=time.perf_counter() - started_at,
    )
    return engine
