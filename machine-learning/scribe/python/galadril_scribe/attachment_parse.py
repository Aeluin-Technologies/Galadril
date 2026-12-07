"""Receive one Gateway-admitted mail attachment for technical decoding."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import os
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

import httpx
from fastapi import FastAPI, HTTPException, Request, Response
from galadril_ontology.effect_deadline import (
    EFFECT_COMPLETE_HEADER,
    EFFECT_DEADLINE_HEADER,
    effect_request_timeout,
)
from pydantic import Field, StrictBool, ValidationError
from structlog.stdlib import get_logger

from galadril_scribe.gol_transport import scientific_effect_window
from galadril_scribe.retrieval_contracts import (
    Contract,
    DocumentMime,
    ParsedDocument,
)
from galadril_scribe.retrieval_runtime import DocumentRuntime

_RECEIVER_PATH = "/internal/gol/attachment-receiver"
_RECEIVER_HEADER = "x-galadril-scribe-attachment-key"
_ATTACHMENT_LIMIT = 12 * 1024 * 1024
_CLAIM_LIMIT = 8192
_ACK_LIMIT = 1024
logger = get_logger(__name__)


class _AttachmentParse(Contract):
    grant: str = Field(
        min_length=32, max_length=4096, pattern=r"^[A-Za-z0-9._-]+$", repr=False
    )
    tenant_id: str = Field(alias="tenantId", pattern=r"^[A-Za-z0-9_-]{1,64}$")
    source_key: str = Field(
        alias="sourceKey", min_length=1, max_length=1024, repr=False
    )
    mime: DocumentMime
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$", repr=False)


class _ReceiverAck(Contract):
    allowed: StrictBool


class _AttachmentAuthority:
    """Verify a live, single-use grant against the trusted Gateway receiver."""

    def __init__(
        self, client: httpx.AsyncClient, url: str, receiver_key: bytes
    ) -> None:
        self._client = client
        self._url = url
        self._header = {_RECEIVER_HEADER: receiver_key.hex()}

    @classmethod
    def from_environment(
        cls, client: httpx.AsyncClient
    ) -> _AttachmentAuthority | None:
        url = os.getenv("SCRIBE_GOL_ATTACHMENT_AUTHORITY_URL")
        key_path = os.getenv("SCRIBE_GOL_ATTACHMENT_KEY_FILE")
        if url is None and key_path is None:
            return None
        if not url or not key_path or not Path(key_path).is_absolute():
            raise ValueError(
                "Incomplete attachment receiver authority configuration"
            )
        parsed = urlsplit(url)
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.path != _RECEIVER_PATH
            or parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError("Invalid attachment receiver authority URL")

        receiver_key = Path(key_path).read_bytes()
        if len(receiver_key) != 32:
            raise ValueError("Invalid attachment receiver credential")
        return cls(client, url, receiver_key)

    async def claim(
        self, attachment: _AttachmentParse, *, request_id: str, deadline_ms: int
    ) -> bytes:
        """Receive the exact admitted bytes from the authenticated authority."""
        content = await self._exchange(
            "consume",
            attachment,
            request_id=request_id,
            deadline_ms=deadline_ms,
        )
        if (
            not content
            or hashlib.sha256(content).hexdigest() != attachment.sha256
        ):
            raise HTTPException(503, "Attachment integrity unavailable")
        return bytes(content)

    async def finish(
        self, attachment: _AttachmentParse, *, request_id: str, deadline_ms: int
    ) -> None:
        """Require an authenticated terminal acknowledgement for this claim."""
        result = await self._exchange(
            "finish", attachment, request_id=request_id, deadline_ms=deadline_ms
        )
        try:
            allowed = _ReceiverAck.model_validate_json(result).allowed
        except ValidationError:
            raise HTTPException(
                503, "Attachment authorization unavailable"
            ) from None
        if not allowed:
            raise HTTPException(403, "Attachment authorization denied")

    async def _exchange(
        self,
        action: Literal["consume", "finish"],
        attachment: _AttachmentParse,
        *,
        request_id: str,
        deadline_ms: int,
    ) -> bytearray:
        limit, media_type = (
            (_ATTACHMENT_LIMIT, "application/octet-stream")
            if action == "consume"
            else (_ACK_LIMIT, "application/json")
        )
        try:
            async with self._client.stream(
                "POST",
                self._url,
                headers=self._header,
                json={
                    "action": action,
                    "grant": attachment.grant,
                    "tenantId": attachment.tenant_id,
                    "sourceKey": attachment.source_key,
                    "sha256": attachment.sha256,
                    "mime": attachment.mime,
                    "requestId": request_id,
                    "deadlineMs": deadline_ms,
                },
                follow_redirects=False,
                timeout=5.0,
            ) as response:
                if response.status_code in {401, 403, 404, 409}:
                    raise HTTPException(403, "Attachment authorization denied")
                if (
                    response.status_code != 200
                    or response.headers.get_list("content-type") != [media_type]
                    or "content-encoding" in response.headers
                ):
                    raise HTTPException(
                        503, "Attachment authorization unavailable"
                    )
                body = bytearray()
                async for chunk in response.aiter_bytes(chunk_size=65536):
                    if len(body) + len(chunk) > limit:
                        raise HTTPException(
                            503, "Attachment authorization exceeds limit"
                        )
                    body.extend(chunk)
                return body
        except httpx.HTTPError:
            raise HTTPException(
                503, "Attachment authorization unavailable"
            ) from None


def authorize_utils_request(incoming: Request, key: str) -> None:
    """Require one ASCII Utils workload credential before accepting request bytes."""
    supplied = incoming.headers.getlist("x-utils-key")
    if (
        len(key) < 32
        or not key.isascii()
        or len(supplied) != 1
        or not supplied[0].isascii()
        or not hmac.compare_digest(key, supplied[0])
    ):
        raise HTTPException(403, "Email inference unavailable")


async def read_utils_payload(incoming: Request, limit: int) -> bytearray:
    """Read an authenticated caller's payload within a fixed size and deadline."""
    body = bytearray()
    async with asyncio.timeout(10):
        async for chunk in incoming.stream():
            if len(body) + len(chunk) > limit:
                raise HTTPException(413, "Request exceeds limit")
            body.extend(chunk)
    return body


async def _parse_owned(
    runtime: DocumentRuntime, content: bytes, mime: DocumentMime
) -> ParsedDocument:
    # Keep the HTTP admission slot while the native decoder still owns work.
    task = asyncio.create_task(runtime.parse_local(content, mime))
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        while not task.done():
            try:
                await asyncio.wait((task,))
            except asyncio.CancelledError:
                continue
        if not task.cancelled() and isinstance(
            error := task.exception(), Exception
        ):
            logger.warning(
                "attachment.decoder_failed_after_cancellation",
                error_type=type(error).__name__,
            )
        raise


def install_scoped_attachment_parser(
    app: FastAPI,
    runtime: DocumentRuntime,
    client: httpx.AsyncClient,
    utils_key: str,
    slots: asyncio.Semaphore,
) -> None:
    """Install fenced extraction when the dedicated authority is configured."""
    authority = _AttachmentAuthority.from_environment(client)
    if authority is None:
        return

    @app.post("/utils/parse-attachment")
    async def parse_admitted_attachment(incoming: Request) -> Response:
        authorize_utils_request(incoming, utils_key)
        async with scientific_effect_window(incoming) as request_id:
            raw_deadline = incoming.headers.get(EFFECT_DEADLINE_HEADER)
            if request_id is None or raw_deadline is None:
                raise HTTPException(422, "Attachment effect identity required")
            deadline_ms = int(raw_deadline)
            async with slots:
                try:
                    body = await read_utils_payload(incoming, _CLAIM_LIMIT)
                    attachment = _AttachmentParse.model_validate_json(body)
                except ValidationError:
                    raise HTTPException(
                        422, "Attachment request rejected"
                    ) from None

                content = await authority.claim(
                    attachment,
                    request_id=request_id,
                    deadline_ms=deadline_ms,
                )
                effect_request_timeout(raw_deadline)
                try:
                    parsed = await _parse_owned(
                        runtime, content, attachment.mime
                    )
                    response = Response(
                        parsed.model_dump_json(), media_type="application/json"
                    )
                except (ValueError, RuntimeError):
                    raise HTTPException(
                        503, "Attachment parsing unavailable"
                    ) from None
                await authority.finish(
                    attachment,
                    request_id=request_id,
                    deadline_ms=deadline_ms,
                )
        response.headers[EFFECT_COMPLETE_HEADER] = request_id
        return response
