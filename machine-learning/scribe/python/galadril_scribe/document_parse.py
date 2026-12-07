"""Receive one Gateway-admitted document for technical decoding."""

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
from pydantic import StrictBool, ValidationError
from structlog.stdlib import get_logger

from galadril_scribe.gol_transport import scientific_effect_window
from galadril_scribe.retrieval_contracts import (
    Contract,
    DocumentMime,
    DocumentParse,
    ParsedDocument,
)
from galadril_scribe.retrieval_runtime import DocumentRuntime

_RECEIVER_KEY_FILE = Path(
    "/run/gol-scribe-document-receiver-secrets/receiver-key"
)
_CALLER_KEY_FILE = Path("/run/gol-scribe-document-caller-secrets/caller-key")
_KEY_BYTES = 32
_RECEIVER_PATH = "/internal/gol/document-receiver"
_RECEIVER_HEADER = "x-galadril-scribe-document-receiver-key"
_CALLER_HEADER = "x-galadril-scribe-document-parse-key"
_DOCUMENT_LIMIT = 12 * 1024 * 1024
_CLAIM_LIMIT = 8192
_ACK_LIMIT = 1024
logger = get_logger(__name__)


class _ReceiverAck(Contract):
    allowed: StrictBool


class _DocumentAuthority:
    """Verify a live, single-use grant against the trusted Gateway receiver."""

    def __init__(
        self,
        client: httpx.AsyncClient,
        url: str,
        receiver_key: bytes,
        caller_key: bytes,
    ) -> None:
        self._client = client
        self._url = url
        self._header = {_RECEIVER_HEADER: receiver_key.hex()}
        self._caller_key = caller_key.hex()

    @classmethod
    def from_environment(
        cls, client: httpx.AsyncClient
    ) -> _DocumentAuthority | None:
        url = os.getenv("SCRIBE_GOL_DOCUMENT_AUTHORITY_URL")
        receiver_path = os.getenv("SCRIBE_GOL_DOCUMENT_RECEIVER_KEY_FILE")
        caller_path = os.getenv("SCRIBE_GOL_DOCUMENT_CALLER_KEY_FILE")
        if url is None and receiver_path is None and caller_path is None:
            return None
        if not url or not receiver_path or not caller_path:
            raise ValueError(
                "Incomplete document parser authority configuration"
            )
        if receiver_path != str(_RECEIVER_KEY_FILE) or caller_path != str(
            _CALLER_KEY_FILE
        ):
            raise ValueError("Invalid document parser secret mounts")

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
            raise ValueError("Invalid document receiver authority URL")

        # One extra byte detects an oversized mount without loading its contents.
        with (
            _RECEIVER_KEY_FILE.open("rb") as receiver_mount,
            _CALLER_KEY_FILE.open("rb") as caller_mount,
        ):
            receiver_key = receiver_mount.read(_KEY_BYTES + 1)
            caller_key = caller_mount.read(_KEY_BYTES + 1)
        if (
            len(receiver_key) != _KEY_BYTES
            or len(caller_key) != _KEY_BYTES
            or hmac.compare_digest(receiver_key, caller_key)
        ):
            raise ValueError("Invalid document parser credentials")
        return cls(client, url, receiver_key, caller_key)

    def verify_caller(self, incoming: Request) -> None:
        """Authenticate the dedicated parser caller before reading its request."""
        supplied = incoming.headers.getlist(_CALLER_HEADER)
        if (
            len(supplied) != 1
            or not supplied[0].isascii()
            or not hmac.compare_digest(self._caller_key, supplied[0])
        ):
            raise HTTPException(403, "Document parsing unavailable")

    async def claim(
        self, document: DocumentParse, *, request_id: str, deadline_ms: int
    ) -> bytes:
        """Receive the exact admitted bytes from the authenticated authority."""
        content = await self._exchange(
            "consume",
            document,
            request_id=request_id,
            deadline_ms=deadline_ms,
        )
        if (
            not content
            or hashlib.sha256(content).hexdigest() != document.sha256
        ):
            raise HTTPException(503, "Document integrity unavailable")
        return bytes(content)

    async def finish(
        self, document: DocumentParse, *, request_id: str, deadline_ms: int
    ) -> None:
        """Require an authenticated terminal acknowledgement for this claim."""
        result = await self._exchange(
            "finish", document, request_id=request_id, deadline_ms=deadline_ms
        )
        try:
            allowed = _ReceiverAck.model_validate_json(result).allowed
        except ValidationError:
            raise HTTPException(
                503, "Document authorization unavailable"
            ) from None
        if not allowed:
            raise HTTPException(403, "Document authorization denied")

    async def _exchange(
        self,
        action: Literal["consume", "finish"],
        document: DocumentParse,
        *,
        request_id: str,
        deadline_ms: int,
    ) -> bytearray:
        limit, media_type = (
            (_DOCUMENT_LIMIT, "application/octet-stream")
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
                    "grant": document.grant,
                    "sha256": document.sha256,
                    "mime": document.mime,
                    "requestId": request_id,
                    "deadlineMs": deadline_ms,
                },
                follow_redirects=False,
                timeout=5.0,
            ) as response:
                if response.status_code in {401, 403, 404, 409}:
                    raise HTTPException(403, "Document authorization denied")
                if (
                    response.status_code != 200
                    or response.headers.get_list("content-type") != [media_type]
                    or "content-encoding" in response.headers
                ):
                    raise HTTPException(
                        503, "Document authorization unavailable"
                    )
                body = bytearray()
                async for chunk in response.aiter_bytes(chunk_size=65536):
                    if len(body) + len(chunk) > limit:
                        raise HTTPException(
                            503, "Document authorization exceeds limit"
                        )
                    body.extend(chunk)
                return body
        except httpx.HTTPError:
            raise HTTPException(
                503, "Document authorization unavailable"
            ) from None


async def _read_claim(incoming: Request) -> DocumentParse:
    body = bytearray()
    async with asyncio.timeout(10):
        async for chunk in incoming.stream():
            if len(body) + len(chunk) > _CLAIM_LIMIT:
                raise HTTPException(413, "Document request exceeds limit")
            body.extend(chunk)
    return DocumentParse.model_validate_json(body)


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
                "document.decoder_failed_after_cancellation",
                error_type=type(error).__name__,
            )
        raise


def install_document_parser(
    app: FastAPI,
    runtime: DocumentRuntime,
    client: httpx.AsyncClient,
    slots: asyncio.Semaphore,
) -> None:
    """Install fenced extraction when the dedicated authority is configured."""
    authority = _DocumentAuthority.from_environment(client)
    if authority is None:
        return

    @app.post("/internal/documents/parse")
    async def parse_admitted_document(incoming: Request) -> Response:
        authority.verify_caller(incoming)
        async with scientific_effect_window(incoming) as request_id:
            raw_deadline = incoming.headers.get(EFFECT_DEADLINE_HEADER)
            if request_id is None or raw_deadline is None:
                raise HTTPException(422, "Document effect identity required")
            deadline_ms = int(raw_deadline)
            async with slots:
                try:
                    document = await _read_claim(incoming)
                except ValidationError:
                    raise HTTPException(
                        422, "Document request rejected"
                    ) from None

                content = await authority.claim(
                    document,
                    request_id=request_id,
                    deadline_ms=deadline_ms,
                )
                effect_request_timeout(raw_deadline)
                try:
                    parsed = await _parse_owned(runtime, content, document.mime)
                    response = Response(
                        parsed.model_dump_json(), media_type="application/json"
                    )
                except (ValueError, RuntimeError):
                    raise HTTPException(
                        503, "Document parsing unavailable"
                    ) from None
                await authority.finish(
                    document,
                    request_id=request_id,
                    deadline_ms=deadline_ms,
                )
        response.headers[EFFECT_COMPLETE_HEADER] = request_id
        return response
