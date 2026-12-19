"""Actor-local inference engine initialization without dataframe runtimes."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from contextvars import copy_context
from dataclasses import dataclass, field
from functools import partial
from threading import Event

from galadril_inference.common.types import PredictionRequest, PredictionResult
from galadril_inference.core.engine import InferenceEngine
from galadril_inference.storage.s3 import S3Loader
from structlog.stdlib import get_logger

from galadril_vision.adapters.model_policy import (
    broker_configured,
    native_allowed,
)

logger = get_logger(__name__)

_BROKER_ONLY = frozenset(
    (
        "qwen_embedding",
        "bge_m3",
        "bge_reranker_v2_m3",
        "qwen3_reranker",
        "galadril_inference.models.embedding.bgem3.BgeM3Model",
        "galadril_inference.models.embedding.qwen3.Qwen3EmbeddingModel",
        "galadril_inference.models.embedding.qwen_vl.Qwen3VLEmbeddingModel",
        "galadril_inference.models.qwen_reranking.QwenRerankerModel",
        "galadril_inference.models.reranking.BgeRerankerModel",
        "core.model.bgem3",
        "core.model.qwen3",
        "core.model.bge-reranker",
        "core.model.qwen3-reranker",
    )
)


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
    """Run native prediction without releasing its admission slot early.

    Args:
        engine: Actor-owned engine containing the loaded model.
        request: Model choice and features for one admitted command.

    Returns:
        The result produced by the engine in the command's trace context.

    Raises:
        asyncio.CancelledError: If the command is cancelled. The native call
            is drained and its result is discarded before cancellation returns.
        Exception: If native prediction fails while the command is active.
    """
    return await run_admitted(
        request.model_name, partial(engine.predict, request)
    )


async def run_admitted[T](
    model: str, operation: Callable[[], T], *, cancel: Event | None = None
) -> T:
    """Drain blocking work before releasing the owning admission on cancellation."""
    loop = asyncio.get_running_loop()
    invoke = partial(copy_context().run, operation)
    native = loop.run_in_executor(None, invoke)

    try:
        return await asyncio.shield(native)
    except asyncio.CancelledError:
        if cancel is not None:
            cancel.set()
        while not native.done():
            try:
                # Waiting for completion does not propagate the native outcome.
                await asyncio.wait((native,))
            except asyncio.CancelledError:
                continue

        if not native.cancelled() and isinstance(
            error := native.exception(), Exception
        ):
            logger.warning(
                "ray_actor_cancelled_prediction_failed",
                model=model,
                error_type=type(error).__name__,
            )

        raise


async def get_inference_engine(
    *,
    model_name: str,
    bindings: frozenset[str] = frozenset(),
    models_bucket: str,
    models_prefix: str,
    endpoint_url: str | None,
    access_key: str | None,
    secret_key: str | None,
    region_name: str,
) -> InferenceEngine:
    """Share model initialization for an exact artifact origin in this worker.

    Args:
        model_name: Model identifier in the configured registry.
        bindings: Additional native names linked by an isolated test assembly.
        models_bucket: Artifact bucket.
        models_prefix: Artifact prefix within the bucket.
        endpoint_url: Optional custom storage endpoint.
        access_key: Optional storage access key.
        secret_key: Optional storage secret key.
        region_name: Artifact storage region.

    Returns:
        A ready engine shared by commands with the same model and origin.

    Raises:
        asyncio.CancelledError: If the caller is cancelled. Other commands
            can still use the pending initialization.
        Exception: If initialization fails. Its entry is evicted for retry.
    """
    if model_name.strip() in _BROKER_ONLY or (
        not native_allowed(model_name)
        and (model_name not in bindings or broker_configured())
    ):
        raise ValueError("Inference requires a logical model slot")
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
            _load_inference_engine(key),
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


async def _load_inference_engine(key: EngineKey) -> InferenceEngine:
    """Load the artifact from the origin recorded in the cache key."""
    started_at = time.perf_counter()
    loader = S3Loader(
        bucket=key.bucket,
        prefix=key.prefix,
        endpoint_url=key.endpoint_url,
        aws_access_key=key.access_key,
        aws_secret_key=key.secret_key,
        aws_region=key.region,
    )
    engine = InferenceEngine(loader=loader)
    await engine.load_model(key.model_name)
    logger.info(
        "ray_actor_model_loaded",
        model=key.model_name,
        duration_seconds=time.perf_counter() - started_at,
    )
    return engine
