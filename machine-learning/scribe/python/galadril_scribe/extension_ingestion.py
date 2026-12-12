"""Provide document parsing to the authenticated ingestion workload."""

from __future__ import annotations

import asyncio
import hmac
import os
from pathlib import Path
from typing import TYPE_CHECKING

from fastapi import FastAPI, HTTPException, Request
from pydantic import ValidationError

if TYPE_CHECKING:
    from galadril_scribe.runtime import Runtime


def _authorize_extension_request(incoming: Request, key: str) -> None:
    """Require one ASCII extension workload credential before accepting request bytes."""
    supplied = incoming.headers.getlist("x-extension-key")
    if (
        len(key) < 32
        or not key.isascii()
        or len(supplied) != 1
        or not supplied[0].isascii()
        or not hmac.compare_digest(key, supplied[0])
    ):
        raise HTTPException(403, "Document inference unavailable")


async def _read_extension_payload(incoming: Request, limit: int) -> bytearray:
    """Read an authenticated caller's payload within a fixed size and deadline."""
    body = bytearray()
    async with asyncio.timeout(10):
        async for chunk in incoming.stream():
            if len(body) + len(chunk) > limit:
                raise HTTPException(413, "Request exceeds limit")
            body.extend(chunk)
    return body


def install_extension_ingestion(
    app: FastAPI,
    runtime: Runtime,
    *,
    parse_slots: asyncio.Semaphore | None = None,
) -> None:
    """Register only authenticated document parsing for extension ingestion."""
    key_file = os.environ.get("EXTENSION_SERVICE_KEY_FILE")
    key = Path(key_file).read_text().strip() if key_file else ""
    slots = parse_slots if parse_slots is not None else asyncio.Semaphore(2)

    @app.post("/internal/extensions/v1/parse")
    async def parse_attachment(incoming: Request) -> dict[str, object]:
        """Uses native document parsing without publishing, indexing or model tool authority."""
        _authorize_extension_request(incoming, key)
        from galadril_scribe.retrieval_contracts import ParseDocument

        try:
            async with asyncio.timeout(120), slots:
                body = await _read_extension_payload(incoming, 17 * 1024 * 1024)
                parsed = await runtime.documents.parse(
                    ParseDocument.model_validate_json(body)
                )
                return parsed.model_dump(mode="json")
        except (ValidationError, ValueError, RuntimeError, TimeoutError):
            raise HTTPException(503, "Document parsing unavailable") from None
