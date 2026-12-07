"""Retain the caller's protected transfer budget while receiving and executing."""

import asyncio
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import HTTPException, Request
from galadril_ontology.effect_deadline import (
    EFFECT_DEADLINE_HEADER,
    effect_request_timeout,
)


@asynccontextmanager
async def scientific_effect_window(incoming: Request) -> AsyncGenerator[None]:
    """Clamp private requests to their wire deadline before model admission."""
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
        yield
        return

    try:
        async with asyncio.timeout(remaining):
            yield
    except TimeoutError:
        raise HTTPException(
            408, "Scientific effect deadline exceeded"
        ) from None
