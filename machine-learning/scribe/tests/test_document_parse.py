"""Check the exact document grant boundary around the real decoder."""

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
from galadril_scribe.document_parse import install_document_parser
from galadril_scribe.retrieval_contracts import DocumentMime, ParsedDocument
from galadril_scribe.retrieval_runtime import DocumentRuntime
from pydantic import TypeAdapter

_CALLER_KEY = b"c" * 32
_RECEIVER_KEY = b"r" * 32
_GATEWAY = "http://gateway/internal/gol/document-receiver"
_REQUEST_ID = "a" * 32
_GRANT = "b" * 48
_BYTES = b"Authorized document."
_HASH = hashlib.sha256(_BYTES).hexdigest()
_JSON = TypeAdapter(dict[str, object])


def _headers() -> dict[str, str]:
    return {
        "x-galadril-scribe-document-parse-key": _CALLER_KEY.hex(),
        EFFECT_REQUEST_HEADER: _REQUEST_ID,
        EFFECT_DEADLINE_HEADER: str(time.time_ns() // 1_000_000 + 5_000),
    }


def _document() -> dict[str, object]:
    return {
        "grant": _GRANT,
        "mime": "text/plain",
        "sha256": _HASH,
    }


def _raw_document(content: bytes = _BYTES) -> httpx.Response:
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
) -> tuple[Path, Path]:
    key = tmp_path / "receiver-key"
    caller = tmp_path / "caller-key"
    key.write_bytes(_RECEIVER_KEY)
    caller.write_bytes(_CALLER_KEY)
    monkeypatch.setattr(
        "galadril_scribe.document_parse._RECEIVER_KEY_FILE", key
    )
    monkeypatch.setattr(
        "galadril_scribe.document_parse._CALLER_KEY_FILE", caller
    )
    monkeypatch.setenv("SCRIBE_GOL_DOCUMENT_AUTHORITY_URL", _GATEWAY)
    monkeypatch.setenv("SCRIBE_GOL_DOCUMENT_RECEIVER_KEY_FILE", str(key))
    monkeypatch.setenv("SCRIBE_GOL_DOCUMENT_CALLER_KEY_FILE", str(caller))
    return key, caller


@pytest.mark.anyio
async def test_scoped_route_is_disabled_without_receiver_mounts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("SCRIBE_GOL_DOCUMENT_AUTHORITY_URL", raising=False)
    monkeypatch.delenv("SCRIBE_GOL_DOCUMENT_RECEIVER_KEY_FILE", raising=False)
    monkeypatch.delenv("SCRIBE_GOL_DOCUMENT_CALLER_KEY_FILE", raising=False)

    def unexpected(_request: httpx.Request) -> httpx.Response:
        pytest.fail("disabled receiver contacted the authority")

    app = FastAPI()
    async with (
        httpx.AsyncClient(transport=httpx.MockTransport(unexpected)) as gateway,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://scribe"
        ) as client,
    ):
        install_document_parser(
            app, DocumentRuntime(), gateway, asyncio.Semaphore(2)
        )
        response = await client.post(
            "/internal/documents/parse", json=_document(), headers=_headers()
        )

    assert response.status_code == 404
    assert EFFECT_COMPLETE_HEADER not in response.headers


@pytest.mark.anyio
async def test_partial_authority_configuration_fails_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SCRIBE_GOL_DOCUMENT_AUTHORITY_URL", _GATEWAY)
    monkeypatch.delenv("SCRIBE_GOL_DOCUMENT_RECEIVER_KEY_FILE", raising=False)
    monkeypatch.delenv("SCRIBE_GOL_DOCUMENT_CALLER_KEY_FILE", raising=False)
    async with httpx.AsyncClient() as client:
        with pytest.raises(ValueError, match="Incomplete document parser"):
            install_document_parser(
                FastAPI(), DocumentRuntime(), client, asyncio.Semaphore(2)
            )


@pytest.mark.anyio
@pytest.mark.usefixtures("gateway_credentials")
@pytest.mark.parametrize("role", ("RECEIVER", "CALLER"))
async def test_authority_cannot_select_an_alternate_key_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, role: str
) -> None:
    alternate = tmp_path / "alternate-key"
    alternate.write_bytes(b"x" * 32)
    monkeypatch.setenv(f"SCRIBE_GOL_DOCUMENT_{role}_KEY_FILE", str(alternate))

    async with httpx.AsyncClient() as client:
        with pytest.raises(
            ValueError, match="Invalid document parser secret mounts"
        ):
            install_document_parser(
                FastAPI(), DocumentRuntime(), client, asyncio.Semaphore(2)
            )


@pytest.mark.anyio
@pytest.mark.parametrize("role", ("receiver", "caller"))
async def test_authority_rejects_oversized_mounted_keys(
    gateway_credentials: tuple[Path, Path], role: str
) -> None:
    receiver, caller = gateway_credentials
    oversized = receiver if role == "receiver" else caller
    oversized.write_bytes(b"x" * 33)

    async with httpx.AsyncClient() as client:
        with pytest.raises(
            ValueError, match="Invalid document parser credentials"
        ):
            install_document_parser(
                FastAPI(), DocumentRuntime(), client, asyncio.Semaphore(2)
            )


@pytest.mark.anyio
@pytest.mark.usefixtures("gateway_credentials")
async def test_exact_receiver_claim_brackets_real_extraction() -> None:
    headers = _headers()
    calls: list[object] = []

    def authorize(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == _GATEWAY
        assert (
            request.headers["x-galadril-scribe-document-receiver-key"]
            == _RECEIVER_KEY.hex()
        )
        body = _JSON.validate_json(request.content)
        action = body.pop("action")
        assert body == {
            "grant": _GRANT,
            "sha256": _HASH,
            "mime": "text/plain",
            "requestId": _REQUEST_ID,
            "deadlineMs": int(headers[EFFECT_DEADLINE_HEADER]),
        }
        calls.append(action)
        if action == "consume":
            return _raw_document()
        return httpx.Response(200, json={"allowed": True})

    app = FastAPI()
    async with (
        httpx.AsyncClient(transport=httpx.MockTransport(authorize)) as gateway,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://scribe"
        ) as client,
    ):
        install_document_parser(
            app, DocumentRuntime(), gateway, asyncio.Semaphore(2)
        )
        response = await client.post(
            "/internal/documents/parse", json=_document(), headers=headers
        )
        old_route = await client.post(
            "/internal/extensions/v1/parse-attachment",
            json=_document(),
            headers=headers,
        )
    assert old_route.status_code == 404

    assert response.status_code == 200
    assert response.headers.get_list(EFFECT_COMPLETE_HEADER) == [_REQUEST_ID]
    assert [
        unit.text
        for unit in ParsedDocument.model_validate_json(response.content).units
    ] == ["Authorized document."]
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
        "caller_url",
        "caller_tenant",
        "caller_path",
        "mime",
        "denied",
        "invalid_ack",
        "wrong_bytes",
        "empty",
        "size",
        "finish",
        "invalid_finish",
    ],
)
async def test_unverified_or_unfinished_document_has_no_terminal_proof(
    reason: str,
) -> None:
    headers = _headers()
    if reason == "key":
        headers["x-galadril-scribe-document-parse-key"] = _RECEIVER_KEY.hex()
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
                return _raw_document(b"substituted bytes")
            if reason == "empty":
                return _raw_document(b"")
            if reason == "size":
                return _raw_document(b"x" * (12 * 1024 * 1024 + 1))
            return _raw_document()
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
            install_document_parser(
                app,
                DocumentRuntime(),
                gateway,
                asyncio.Semaphore(2),
            )
            body = _document()
            match reason:
                case "caller_bytes":
                    body["content"] = "Untrusted bytes"
                case "caller_url":
                    body["url"] = "https://not-the-authority.test/object"
                case "caller_tenant":
                    body["tenantId"] = "another-tenant"
                case "caller_path":
                    body["sourceKey"] = "tenant/remote/object"
                case "mime":
                    body["mime"] = "text/html"
                case _:
                    pass
            response = await client.post(
                "/internal/documents/parse",
                json=body,
                headers=headers,
            )

    assert response.status_code != 200
    assert EFFECT_COMPLETE_HEADER not in response.headers
    if reason in {
        "key",
        "request",
        "expired",
        "caller_bytes",
        "caller_url",
        "caller_tenant",
        "caller_path",
        "mime",
    }:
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
async def test_cancelled_document_holds_slot_until_native_decoder_settles() -> (
    None
):
    calls: list[object] = []

    def authorize(request: httpx.Request) -> httpx.Response:
        action = _JSON.validate_json(request.content)["action"]
        calls.append(action)
        return _raw_document()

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
            install_document_parser(app, DocumentRuntime(), gateway, slots)
            pending = asyncio.create_task(
                client.post(
                    "/internal/documents/parse",
                    json=_document(),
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
