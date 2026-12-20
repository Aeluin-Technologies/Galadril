"""Input services must use the authorized upload protocol without leaking credentials."""

import asyncio
import base64
import hashlib

import httpx
import pytest
from galadril_plugin_runtime.ingestion import (
    IngestionClient,
    IngestionError,
    IngestionSettings,
)
from pydantic import JsonValue, TypeAdapter

_JSON = TypeAdapter(dict[str, JsonValue])
_DIGEST = base64.b64encode(hashlib.sha256(b"document").digest()).decode()
_HEADERS = [
    {"name": "if-none-match", "value": "*"},
    {"name": "x-amz-checksum-sha256", "value": _DIGEST},
    {"name": "content-type", "value": "text/plain"},
]
_NONCE = "aB" * 16
_FINALIZED = f"tenant/raw/email/{_NONCE}/message.txt"


@pytest.mark.parametrize("service", [False, True])
def test_ingestion_stages_without_credentials_and_finalizes_before_receipt(
    service: bool,
) -> None:
    calls: list[str] = []

    async def token() -> str:
        return "private-token"

    async def transport(request: httpx.Request) -> httpx.Response:
        if request.url.host == "storage":
            assert "authorization" not in request.headers
            assert "cookie" not in request.headers
            assert request.content == b"document"
            assert request.headers["if-none-match"] == "*"
            assert request.headers["x-amz-checksum-sha256"] == _DIGEST
            assert request.headers["content-type"] == "text/plain"
            calls.append("put")
            return httpx.Response(200)
        if service:
            assert request.headers["x-extension-key"] == "private-token"
            assert "authorization" not in request.headers
            envelope = _JSON.validate_json(request.content)
            assert envelope["tenant"] == "tenant" and envelope["user"] == "user"
        else:
            assert request.headers["authorization"] == "Bearer private-token"
        if (
            b"requestStagingUpload" in request.content
            or b'"operation":"stage"' in request.content
        ):
            body = _JSON.validate_json(request.content)
            variables = body if service else body["variables"]
            assert isinstance(variables, dict)
            declaration = variables["declaration"]
            assert isinstance(declaration, dict)
            assert declaration["name"] == "message.txt"
            assert declaration["checksum"] == _DIGEST
            assert declaration["size"] == 8
            assert declaration["mime"] == "text/plain"
            assert declaration["idempotencyKey"]
            calls.append("stage")
            return httpx.Response(
                200,
                json={
                    "data": {
                        "requestStagingUpload": {
                            "stageStatus": "reserved",
                            "headers": _HEADERS,
                            "stagingKey": "tenant/user/email/" + _NONCE,
                            "uploadUrl": f"https://storage/staging/tenant/user/email/{_NONCE}?signature=private",
                        }
                    }
                },
            )
        calls.append("complete")
        assert b'"group":"email"' in request.content
        assert ("tenant/user/email/" + _NONCE).encode() in request.content
        return httpx.Response(
            200,
            json={"data": {"completeUpload": _FINALIZED}},
        )

    async def run() -> None:
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(transport),
            headers={
                "authorization": "default-secret",
                "cookie": "private-cookie",
            },
        ) as http:
            client = IngestionClient(
                IngestionSettings(
                    authentication="service" if service else "bearer",
                    gateway_url="https://gateway/internal/extensions/v1/ingestion"
                    if service
                    else "https://gateway/graphql",
                    storage_origins=("https://storage",),
                    tenant_id="tenant",
                    subject="user",
                    group_id="email",
                ),
                http,
                token,
            )
            receipt = await client.upload(
                b"document", name="message.txt", content_type="text/plain"
            )
            assert receipt.key == _FINALIZED

    asyncio.run(run())
    assert calls == ["stage", "put", "complete"]


@pytest.mark.parametrize("service", [False, True])
def test_restart_reuses_admission_without_requesting_another_write(
    service: bool,
) -> None:
    """A lost final receipt cannot cause a second object or a second transfer."""
    identifiers: list[JsonValue] = []
    puts = 0
    attempts = 0

    async def token() -> str:
        return "fixture"

    def transport(request: httpx.Request) -> httpx.Response:
        nonlocal puts, attempts
        if request.method == "PUT":
            puts += 1
            return httpx.Response(200)
        body = _JSON.validate_json(request.content)
        variables = body if service else body["variables"]
        assert isinstance(variables, dict)
        if "declaration" in variables:
            declaration = variables["declaration"]
            assert isinstance(declaration, dict)
            identifiers.append(declaration["idempotencyKey"])
            return httpx.Response(
                200,
                json={
                    "data": {
                        "requestStagingUpload": {
                            "stageStatus": "admitted"
                            if attempts
                            else "reserved",
                            "headers": [] if attempts else _HEADERS,
                            "stagingKey": "tenant/user/email/" + _NONCE,
                            "uploadUrl": ""
                            if attempts
                            else f"https://storage/staging/tenant/user/email/{_NONCE}",
                        }
                    }
                },
            )
        attempts += 1
        if attempts == 1:
            raise httpx.ReadTimeout("Lost receipt")
        return httpx.Response(
            200, json={"data": {"completeUpload": _FINALIZED}}
        )

    async def run() -> None:
        settings = IngestionSettings(
            authentication="service" if service else "bearer",
            gateway_url="https://gateway/internal/extensions/v1/ingestion"
            if service
            else "https://gateway/graphql",
            tenant_id="tenant",
            subject="user",
            group_id="email",
            storage_origins=("https://storage",),
        )
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(transport)
        ) as http:
            with pytest.raises(IngestionError):
                await IngestionClient(settings, http, token).upload(
                    b"document", name="message.txt", content_type="text/plain"
                )
            receipt = await IngestionClient(settings, http, token).upload(
                b"document", name="message.txt", content_type="text/plain"
            )
            assert receipt.key == _FINALIZED

    asyncio.run(run())
    assert len(identifiers) == 2 and identifiers[0] == identifiers[1]
    assert puts == 1 and attempts == 2


@pytest.mark.parametrize(
    "failure",
    [
        "denied",
        "scope",
        "origin",
        "redirect",
        "finalize",
        "oversized",
        "foreign-receipt",
        "wrong-group",
        "wrong-nonce",
        "wrong-name",
        "mutable-receipt",
    ],
)
def test_ingestion_fails_closed_without_receipts_or_private_errors(
    failure: str,
) -> None:
    calls: list[str] = []

    async def token() -> str:
        return "private-token"

    async def transport(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.host or "")
        if request.url.host == "storage":
            return httpx.Response(
                307 if failure == "redirect" else 200,
                headers={"location": "https://evil/private"},
            )
        if b"requestStagingUpload" in request.content:
            if failure == "denied":
                return httpx.Response(
                    200,
                    json={"errors": [{"message": "private-provider-details"}]},
                )
            return httpx.Response(
                200,
                json={
                    "data": {
                        "requestStagingUpload": {
                            "stageStatus": "reserved",
                            "headers": _HEADERS,
                            "stagingKey": (
                                "other" if failure == "scope" else "tenant"
                            )
                            + "/user/email/"
                            + _NONCE,
                            "uploadUrl": "https://"
                            + ("evil" if failure == "origin" else "storage")
                            + f"/staging/tenant/user/email/{_NONCE}?secret=private",
                        }
                    }
                },
            )
        returned = {
            "foreign-receipt": f"other/raw/email/{_NONCE}/message.txt",
            "wrong-group": f"tenant/raw/private/{_NONCE}/message.txt",
            "wrong-nonce": f"tenant/raw/email/{_NONCE.lower()}/message.txt",
            "wrong-name": f"tenant/raw/email/{_NONCE}/replacement.txt",
            "mutable-receipt": "tenant/raw/email/message.txt",
        }.get(failure)
        if returned is not None:
            return httpx.Response(
                200, json={"data": {"completeUpload": returned}}
            )
        return httpx.Response(
            200, json={"errors": [{"message": "private-provider-details"}]}
        )

    async def run() -> None:
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(transport)
        ) as http:
            client = IngestionClient(
                IngestionSettings(
                    gateway_url="https://gateway/graphql",
                    storage_origins=("https://storage",),
                    tenant_id="tenant",
                    subject="user",
                    group_id="email",
                    max_bytes=8,
                ),
                http,
                token,
            )
            with pytest.raises(IngestionError) as error:
                await client.upload(
                    b"too long document"
                    if failure == "oversized"
                    else b"document",
                    name="message.txt",
                    content_type="text/plain",
                )
            assert "private" not in str(error.value)

    asyncio.run(run())
    if failure in {"denied", "scope", "origin"}:
        assert calls == ["gateway"]
    if failure == "oversized":
        assert not calls


def test_ingestion_has_a_total_deadline_even_with_a_waiting_transport() -> None:
    async def token() -> str:
        return "token"

    async def wait(request: httpx.Request) -> httpx.Response:
        await asyncio.Event().wait()
        return httpx.Response(200)

    async def run() -> None:
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(wait), timeout=None
        ) as http:
            settings = IngestionSettings(
                gateway_url="https://gateway/graphql",
                storage_origins=("https://storage",),
                tenant_id="tenant",
                subject="user",
                group_id="email",
                timeout_seconds=0.01,
            )
            with pytest.raises(IngestionError):
                await IngestionClient(settings, http, token).upload(
                    b"data", name="message.txt", content_type="text/plain"
                )

    asyncio.run(run())


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__]))
