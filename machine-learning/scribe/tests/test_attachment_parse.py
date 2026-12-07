"""Check the exact attachment-capability boundary around the real decoder."""

from __future__ import annotations

import asyncio
import hashlib
import time
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from fastapi import FastAPI
from galadril_ontology.effect_deadline import (
    EFFECT_COMPLETE_HEADER,
    EFFECT_DEADLINE_HEADER,
    EFFECT_REQUEST_HEADER,
)
from galadril_scribe.attachment_parse import install_scoped_attachment_parser
from galadril_scribe.retrieval_contracts import DocumentMime, ParsedDocument
from galadril_scribe.retrieval_runtime import DocumentRuntime
from pydantic import TypeAdapter

_UTILS_KEY = "u" * 48
_RECEIVER_KEY = b"r" * 32
_GATEWAY = "http://gateway/internal/gol/attachment-receiver"
_REQUEST_ID = "a" * 32
_GRANT = "b" * 48
_TENANT = "tenant"
_SOURCE = f"{_TENANT}/raw/email/folder/message-attachment-0"
_BYTES = b"Authorized attachment."
_HASH = hashlib.sha256(_BYTES).hexdigest()
_JSON = TypeAdapter(dict[str, object])


def _headers() -> dict[str, str]:
    return {
        "x-utils-key": _UTILS_KEY,
        EFFECT_REQUEST_HEADER: _REQUEST_ID,
        EFFECT_DEADLINE_HEADER: str(time.time_ns() // 1_000_000 + 5_000),
    }


def _attachment() -> dict[str, object]:
    return {
        "grant": _GRANT,
        "tenantId": _TENANT,
        "sourceKey": _SOURCE,
        "mime": "text/plain",
        "sha256": _HASH,
    }


def _raw_attachment(content: bytes = _BYTES) -> httpx.Response:
    return httpx.Response(
        200,
        content=content,
        headers={"Content-Type": "application/octet-stream"},
    )


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
def gateway_credentials(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    key = tmp_path / "receiver-key"
    key.write_bytes(_RECEIVER_KEY)
    monkeypatch.setenv("SCRIBE_GOL_ATTACHMENT_AUTHORITY_URL", _GATEWAY)
    monkeypatch.setenv("SCRIBE_GOL_ATTACHMENT_KEY_FILE", str(key))


@pytest.mark.anyio
async def test_scoped_route_is_disabled_without_receiver_mounts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("SCRIBE_GOL_ATTACHMENT_AUTHORITY_URL", raising=False)
    monkeypatch.delenv("SCRIBE_GOL_ATTACHMENT_KEY_FILE", raising=False)

    def unexpected(_request: httpx.Request) -> httpx.Response:
        pytest.fail("disabled receiver contacted the authority")

    app = FastAPI()
    async with (
        httpx.AsyncClient(transport=httpx.MockTransport(unexpected)) as gateway,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://scribe"
        ) as client,
    ):
        install_scoped_attachment_parser(
            app, DocumentRuntime(), gateway, _UTILS_KEY, asyncio.Semaphore(2)
        )
        response = await client.post(
            "/utils/parse-attachment", json=_attachment(), headers=_headers()
        )

    assert response.status_code == 404
    assert EFFECT_COMPLETE_HEADER not in response.headers


@pytest.mark.anyio
@pytest.mark.usefixtures("gateway_credentials")
async def test_exact_receiver_claim_brackets_real_extraction() -> None:
    headers = _headers()
    calls: list[object] = []

    def authorize(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == _GATEWAY
        assert (
            request.headers["x-galadril-scribe-attachment-key"]
            == _RECEIVER_KEY.hex()
        )
        body = _JSON.validate_json(request.content)
        action = body.pop("action")
        assert body == {
            "grant": _GRANT,
            "tenantId": _TENANT,
            "sourceKey": _SOURCE,
            "sha256": _HASH,
            "mime": "text/plain",
            "requestId": _REQUEST_ID,
            "deadlineMs": int(headers[EFFECT_DEADLINE_HEADER]),
        }
        calls.append(action)
        if action == "consume":
            return _raw_attachment()
        return httpx.Response(200, json={"allowed": True})

    app = FastAPI()
    async with (
        httpx.AsyncClient(transport=httpx.MockTransport(authorize)) as gateway,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://scribe"
        ) as client,
    ):
        install_scoped_attachment_parser(
            app, DocumentRuntime(), gateway, _UTILS_KEY, asyncio.Semaphore(2)
        )
        response = await client.post(
            "/utils/parse-attachment", json=_attachment(), headers=headers
        )

    assert response.status_code == 200
    assert response.headers.get_list(EFFECT_COMPLETE_HEADER) == [_REQUEST_ID]
    assert [
        unit.text
        for unit in ParsedDocument.model_validate_json(response.content).units
    ] == ["Authorized attachment."]
    assert calls == ["consume", "finish"]


@pytest.mark.anyio
@pytest.mark.usefixtures("gateway_credentials")
@pytest.mark.parametrize(
    "reason",
    [
        "key",
        "request",
        "expired",
        "caller_bytes",
        "denied",
        "invalid_ack",
        "wrong_bytes",
        "empty",
        "size",
        "finish",
        "invalid_finish",
    ],
)
async def test_unverified_or_unfinished_attachment_has_no_terminal_proof(
    reason: str,
) -> None:
    headers = _headers()
    if reason == "key":
        headers["x-utils-key"] = "x" * 48
    if reason == "request":
        del headers[EFFECT_REQUEST_HEADER]
    if reason == "expired":
        headers[EFFECT_DEADLINE_HEADER] = str(time.time_ns() // 1_000_000 - 1)
    calls: list[object] = []

    def authorize(request: httpx.Request) -> httpx.Response:
        action = _JSON.validate_json(request.content)["action"]
        calls.append(action)
        if reason == "denied" or reason == "finish" and action == "finish":
            return httpx.Response(403)
        if action == "consume":
            if reason == "invalid_ack":
                return httpx.Response(200, json={"allowed": 1})
            if reason == "wrong_bytes":
                return _raw_attachment(b"substituted bytes")
            if reason == "empty":
                return _raw_attachment(b"")
            if reason == "size":
                return _raw_attachment(b"x" * (12 * 1024 * 1024 + 1))
            return _raw_attachment()
        return httpx.Response(200, json={"allowed": reason != "invalid_finish"})

    app = FastAPI()
    native = AsyncMock(wraps=DocumentRuntime().parse_local)
    async with (
        httpx.AsyncClient(transport=httpx.MockTransport(authorize)) as gateway,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://scribe"
        ) as client,
    ):
        with patch.object(DocumentRuntime, "parse_local", new=native):
            install_scoped_attachment_parser(
                app,
                DocumentRuntime(),
                gateway,
                _UTILS_KEY,
                asyncio.Semaphore(2),
            )
            body = _attachment()
            if reason == "caller_bytes":
                body["content"] = "Untrusted bytes"
            response = await client.post(
                "/utils/parse-attachment",
                json=body,
                headers=headers,
            )

    assert response.status_code != 200
    assert EFFECT_COMPLETE_HEADER not in response.headers
    if reason in {"key", "request", "expired", "caller_bytes"}:
        assert calls == []
        native.assert_not_awaited()
    elif reason in {"denied", "invalid_ack", "wrong_bytes", "empty", "size"}:
        assert calls == ["consume"]
        native.assert_not_awaited()
    else:
        assert calls == ["consume", "finish"]
        native.assert_awaited_once()


@pytest.mark.anyio
@pytest.mark.usefixtures("gateway_credentials")
async def test_cancelled_attachment_holds_slot_until_native_decoder_settles() -> (
    None
):
    calls: list[object] = []

    def authorize(request: httpx.Request) -> httpx.Response:
        action = _JSON.validate_json(request.content)["action"]
        calls.append(action)
        return _raw_attachment()

    entered = asyncio.Event()
    release = asyncio.Event()

    async def hold(_content: bytes, _mime: DocumentMime) -> ParsedDocument:
        entered.set()
        await release.wait()
        return ParsedDocument(units=())

    slots = asyncio.Semaphore(1)
    app = FastAPI()
    async with (
        httpx.AsyncClient(transport=httpx.MockTransport(authorize)) as gateway,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://scribe"
        ) as client,
    ):
        with patch.object(
            DocumentRuntime, "parse_local", new=AsyncMock(side_effect=hold)
        ):
            install_scoped_attachment_parser(
                app, DocumentRuntime(), gateway, _UTILS_KEY, slots
            )
            pending = asyncio.create_task(
                client.post(
                    "/utils/parse-attachment",
                    json=_attachment(),
                    headers=_headers(),
                )
            )
            try:
                await asyncio.wait_for(entered.wait(), 1)
                pending.cancel()
                await asyncio.sleep(0)
                pending.cancel()
                await asyncio.sleep(0)
                assert slots.locked()
                assert not pending.done()
            finally:
                release.set()
                request = await asyncio.gather(pending, return_exceptions=True)

    assert isinstance(request[0], asyncio.CancelledError)
    assert not slots.locked()
    assert calls == ["consume"]


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "--import-mode=importlib"]))
