"""Unit tests targeting the asynchronous S3 client layer."""

import asyncio
import hashlib
from collections.abc import AsyncGenerator
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Self

import pytest
from galadril_vision.connectors.s3 import client as s3
from galadril_vision.connectors.s3.client import S3Client


@pytest.mark.anyio
async def test_concurrent_connections_share_one_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    context_started = asyncio.Event()
    release = asyncio.Event()
    calls: list[str] = []

    class Context:
        async def __aenter__(self) -> object:
            calls.append("entered")
            context_started.set()
            await release.wait()
            return object()

        async def __aexit__(self, *_args: object) -> None:
            calls.append("closed")

    context = Context()

    def make_context(*_args: object, **_kwargs: object) -> Context:
        return context

    monkeypatch.setattr(
        s3.aioboto3, "Session", lambda: SimpleNamespace(client=make_context)
    )
    client = S3Client(bucket="fixture")

    async with asyncio.timeout(5), asyncio.TaskGroup() as connections:
        connections.create_task(client.connect())
        await context_started.wait()
        connections.create_task(client.connect())
        await asyncio.sleep(0)
        release.set()

    await client.close()
    assert calls == ["entered", "closed"]


@pytest.mark.anyio
async def test_cancelled_connection_keeps_no_partial_context(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    context_started = asyncio.Event()
    calls: list[str] = []

    class Context:
        async def __aenter__(self) -> object:
            calls.append("entered")
            context_started.set()
            if calls == ["entered"]:
                await asyncio.Event().wait()
            return object()

        async def __aexit__(self, *_args: object) -> None:
            calls.append("closed")

    def make_context(*_args: object, **_kwargs: object) -> Context:
        return Context()

    monkeypatch.setattr(
        s3.aioboto3, "Session", lambda: SimpleNamespace(client=make_context)
    )
    client = S3Client(bucket="fixture")

    async with asyncio.timeout(5):
        connection = asyncio.create_task(client.connect())
        await context_started.wait()
        connection.cancel()
        with pytest.raises(asyncio.CancelledError):
            await connection

        await client.close()
        await client.connect()
        await client.close()

    assert calls == ["entered", "entered", "closed"]


class _Body:
    payload = b"raw_file_payload"

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *_args: object) -> None:
        return None

    async def read(self, amt: int = 1024) -> bytes:
        result, self.payload = self.payload[:amt], self.payload[amt:]
        return result


@dataclass(slots=True)
class _Client:
    """Track SDK calls while providing typed pagination and streaming bodies."""

    connections: list[tuple[str, str | None, str | None, str | None]] = field(
        default_factory=list
    )
    pagination: list[tuple[str, str]] = field(default_factory=list)
    reads: list[tuple[str, str]] = field(default_factory=list)
    ranges: list[str] = field(default_factory=list)
    opens: int = 0
    closes: int = 0

    def client(
        self,
        service: str,
        *,
        endpoint_url: str | None,
        aws_access_key_id: str | None,
        aws_secret_access_key: str | None,
        config: object,
    ) -> Self:
        assert config is not None
        self.connections.append(
            (service, endpoint_url, aws_access_key_id, aws_secret_access_key)
        )
        return self

    async def __aenter__(self) -> Self:
        self.opens += 1
        return self

    async def __aexit__(self, *_args: object) -> None:
        self.closes += 1

    def get_paginator(self, operation: str) -> Self:
        assert operation == "list_objects_v2"
        return self

    async def paginate(
        self, *, Bucket: str, Prefix: str
    ) -> AsyncGenerator[dict[str, object], None]:
        self.pagination.append((Bucket, Prefix))
        yield {
            "Contents": [
                {"Key": "configs/pipeline.yaml"},
                {"Key": "configs/readme.md"},
            ]
        }
        yield {
            "Contents": [
                {"Key": "configs/sub_config.yml"},
                {"Key": "configs/image.png"},
            ]
        }

    async def get_object(
        self, *, Bucket: str, Key: str, Range: str | None = None
    ) -> dict[str, object]:
        self.reads.append((Bucket, Key))
        if Range:
            self.ranges.append(Range)
        return {
            "Body": _Body(),
            "ContentType": "application/x-yaml",
            "ContentLength": 16,
            "Metadata": {
                "tenant": "tenant",
                "authz-origin": "gateway",
                "authz-resource": f"raw:{Key}",
                "ingestion-sha256": hashlib.sha256(
                    b"raw_file_payload"
                ).hexdigest(),
            },
        }


@pytest.fixture
def sdk(monkeypatch: pytest.MonkeyPatch) -> _Client:
    client = _Client()
    monkeypatch.setattr(s3.aioboto3, "Session", lambda: client)
    return client


@pytest.mark.anyio
async def test_s3_client_lifecycle_and_connection(sdk: _Client) -> None:
    client = S3Client(
        bucket="test-bucket", endpoint_url="http://localhost:4566"
    )
    await client.connect()
    assert sdk.opens == 1
    assert sdk.connections == [("s3", "http://localhost:4566", None, None)]

    await client.close()
    await client.close()
    assert sdk.closes == 1

    async with S3Client(bucket="test-bucket"):
        assert sdk.opens == 2

    assert sdk.closes == 2


@pytest.mark.anyio
async def test_s3_client_list_object_keys_filtering(sdk: _Client) -> None:
    async with S3Client(bucket="test-bucket") as client:
        keys = await client.list_object_keys(prefix="configs/")

    assert sdk.pagination == [("test-bucket", "configs/")]
    assert keys == ["configs/pipeline.yaml", "configs/sub_config.yml"]


@pytest.mark.anyio
async def test_s3_client_get_object_bytes_and_metadata(sdk: _Client) -> None:
    async with S3Client(bucket="default-bucket") as client:
        bytes_data = await client.get_object_bytes(key="manifest.yaml")
        content, mime = await client.get_object_with_metadata(
            key="shared.yaml", target_bucket="custom-bucket"
        )

    assert bytes_data == content == b"raw_file_payload"
    assert mime == "application/x-yaml"
    assert sdk.reads == [
        ("default-bucket", "manifest.yaml"),
        ("custom-bucket", "shared.yaml"),
    ]


@pytest.mark.anyio
async def test_bounded_download_rejects_the_overflow_byte(sdk: _Client) -> None:
    """A truncated JSON prefix must not become an authorized input."""
    async with S3Client(bucket="raw") as client:
        with pytest.raises(ValueError, match="budget"):
            await client.get_object_with_metadata("source", max_bytes=15)
        assert await client.get_object_with_metadata(
            "source", max_bytes=16
        ) == (b"raw_file_payload", "application/x-yaml")
    assert sdk.ranges == ["bytes=0-15", "bytes=0-16"]


@pytest.fixture
def anyio_backend() -> str:
    """Runs async contracts on the production asyncio backend."""
    return "asyncio"


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "--import-mode=importlib"]))


@pytest.mark.anyio
async def test_scientific_read_rejects_replaced_bytes_before_decode(
    sdk: _Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    admission = s3.AdmittedObject(
        "tenant",
        hashlib.sha256(b"raw_file_payload").hexdigest(),
        16,
        "application/x-yaml",
    )
    async with S3Client(bucket="default-bucket") as client:
        assert await client.get_object_with_metadata(
            "tenant/source", max_bytes=16, admission=admission
        ) == (b"raw_file_payload", "application/x-yaml")
        monkeypatch.setattr(_Body, "payload", b"raw_file_payloaX")
        with pytest.raises(ValueError, match="digest"):
            await client.get_object_with_metadata(
                "tenant/source", max_bytes=16, admission=admission
            )
        monkeypatch.setattr(_Body, "payload", b"raw_file_payloadX")
        with pytest.raises(ValueError, match="Incomplete"):
            await client.get_object_with_metadata(
                "tenant/source", max_bytes=16, admission=admission
            )
    assert len(sdk.reads) == 3
