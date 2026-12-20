"""Retain the protected transfer budget and correlate terminal responses."""

import asyncio
import re
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from contextvars import ContextVar

from fastapi import HTTPException, Request
from galadril_ontology.effect_deadline import (
    EFFECT_DEADLINE_HEADER,
    EFFECT_REQUEST_HEADER,
    RemoteEffect,
    effect_request_timeout,
)
from pydantic_ai.models import Model
from pydantic_ai.models.openai import OpenAIChatModel, OpenAIResponsesModel
from pydantic_ai.providers.openai import OpenAIProvider

_FENCED_TRANSFER: ContextVar[float | None] = ContextVar(
    "fenced_scribe_transfer", default=None
)
_REQUEST_ID = re.compile(r"[0-9a-f]{32}", re.ASCII)


def is_fenced_scribe_request() -> bool:
    """Whether a private caller expects terminal evidence for this request."""
    return _FENCED_TRANSFER.get() is not None


def delegated_effect() -> tuple[RemoteEffect, float] | None:
    """Preserve the incoming transfer deadline across the model broker hop."""
    deadline = _FENCED_TRANSFER.get()
    return None if deadline is None else (RemoteEffect(), deadline)


def bounded_provider_model(model: Model) -> Model:
    """Disable hidden SDK transport retries for protected model calls."""
    if not is_fenced_scribe_request():
        return model
    if isinstance(model, OpenAIResponsesModel):
        return OpenAIResponsesModel(
            model.model_name,
            provider=OpenAIProvider(
                openai_client=model.client.with_options(max_retries=0),
            ),
            profile=model.profile,
            settings=model.settings,
        )
    if isinstance(model, OpenAIChatModel):
        return OpenAIChatModel(
            model.model_name,
            provider=OpenAIProvider(
                openai_client=model.client.with_options(max_retries=0),
            ),
            profile=model.profile,
            settings=model.settings,
        )
    return model


@asynccontextmanager
async def scientific_effect_window(
    incoming: Request,
) -> AsyncGenerator[str | None]:
    """Admit a bounded request and yield the identity of its completion proof."""
    ids = incoming.headers.getlist(EFFECT_REQUEST_HEADER)
    deadlines = incoming.headers.getlist(EFFECT_DEADLINE_HEADER)
    if ids and (
        len(ids) != 1
        or _REQUEST_ID.fullmatch(ids[0]) is None
        or len(deadlines) != 1
    ):
        raise HTTPException(422, "Invalid scientific effect request")
    try:
        remaining = effect_request_timeout(
            incoming.headers.get(EFFECT_DEADLINE_HEADER)
        )
    except ValueError:
        raise HTTPException(422, "Invalid scientific effect deadline") from None
    except TimeoutError:
        raise HTTPException(
            408, "Scientific effect deadline exceeded"
        ) from None

    if remaining is None:
        yield None
        return

    loop = asyncio.get_running_loop()
    deadline = loop.time() + remaining
    (request_id,) = ids if ids else (None,)
    token = _FENCED_TRANSFER.set(deadline if request_id else None)
    try:
        async with asyncio.timeout_at(deadline):
            yield request_id
        if loop.time() >= deadline:
            raise TimeoutError
    except TimeoutError:
        raise HTTPException(
            408, "Scientific effect deadline exceeded"
        ) from None
    finally:
        _FENCED_TRANSFER.reset(token)
