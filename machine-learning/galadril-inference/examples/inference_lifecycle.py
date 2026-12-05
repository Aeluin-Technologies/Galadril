"""Own loading, native prediction, and cleanup for the media examples."""

from __future__ import annotations

import asyncio
import sys
from collections.abc import Callable

from galadril_inference.common.types import PredictionRequest, PredictionResult
from galadril_inference.core.engine import InferenceEngine
from galadril_inference.models.base import BaseModel


async def run_example_prediction(
    engine: InferenceEngine,
    request: PredictionRequest,
    *,
    initialize: Callable[[BaseModel, str], None] | None = None,
) -> PredictionResult:
    """Await one prediction and release the model after its native work settles."""
    cancellation_requested = asyncio.Event()

    async def predict_and_release() -> PredictionResult:
        await engine.load_model(request.model_name, initialize=initialize)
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
                    f"Model cleanup also failed: {type(cleanup_error).__name__}."
                )

    work = asyncio.create_task(predict_and_release())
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
                f"Model work also failed: {type(error).__name__}."
            )
        raise
