"""S3 client abstraction layer."""

from __future__ import annotations

import asyncio
import hashlib
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from types import TracebackType
from typing import TYPE_CHECKING

import aioboto3
from botocore.config import Config
from structlog.stdlib import get_logger

if TYPE_CHECKING:
    from types_aiobotocore_s3 import S3Client as SDKClient

logger = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class AdmittedObject:
    """Immutable Intake facts authenticated before command dispatch."""

    tenant: str
    sha256: str
    size: int
    media_type: str


@dataclass(frozen=True, slots=True)
class _Connection:
    """Publish the entered client and its cleanup owner together."""

    context: AbstractAsyncContextManager[SDKClient]
    client: SDKClient


class S3Client:
    """Own a reusable S3 connection on one event loop.

    First-use connection and close are serialized. The caller drains in-flight
    object operations before closing the owner.

    Attributes:
        bucket: Default target S3 bucket name.
    """

    def __init__(
        self,
        *,
        bucket: str,
        endpoint_url: str | None = None,
        aws_access_key: str | None = None,
        aws_secret_key: str | None = None,
        aws_region: str = "us-east-1",
    ) -> None:
        """Initializes the connection configuration.

        Args:
            bucket: Default target S3 bucket name.
            endpoint_url: Optional custom S3 endpoint URL.
            aws_access_key: Optional AWS access key ID.
            aws_secret_key: Optional AWS secret access key.
            aws_region: AWS region name. Defaults to "us-east-1".
        """
        self.bucket = bucket
        self._endpoint_url = endpoint_url
        self._aws_access_key = aws_access_key
        self._aws_secret_key = aws_secret_key
        self._aws_region = aws_region

        self._session = aioboto3.Session()
        self._connection: _Connection | None = None
        self._lifecycle = asyncio.Lock()

    async def __aenter__(self) -> S3Client:
        """Enters the asynchronous context and opens the client connection."""
        await self.connect()
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        """Exits the asynchronous context and closes the client connection."""
        await self.close()

    async def connect(self) -> None:
        """Open the client before first use or reuse the established session."""
        await self._connected_client()

    async def _connected_client(self) -> SDKClient:
        """Return one shared SDK client after successful context entry."""
        connection = self._connection
        if connection is not None:
            return connection.client

        async with self._lifecycle:
            connection = self._connection
            if connection is None:
                context = self._session.client(
                    "s3",
                    endpoint_url=self._endpoint_url,
                    aws_access_key_id=self._aws_access_key,
                    aws_secret_access_key=self._aws_secret_key,
                    config=Config(
                        region_name=self._aws_region,
                        signature_version="s3v4",
                        retries={"max_attempts": 3, "mode": "standard"},
                        max_pool_connections=50,
                    ),
                )
                connection = _Connection(context, await context.__aenter__())
                self._connection = connection

            return connection.client

    async def list_object_keys(
        self,
        prefix: str,
        suffix: str | tuple[str, ...] = (".yaml", ".yml"),
    ) -> list[str]:
        """Lists matching configuration keys under the specified prefix.

        Args:
            prefix: S3 key prefix to filter objects.
            suffix: File extension or immutable extension tuple to filter.

        Returns:
            A list of matching object keys.
        """
        client = await self._connected_client()
        paginator = client.get_paginator("list_objects_v2")
        keys: list[str] = []

        async for page in paginator.paginate(Bucket=self.bucket, Prefix=prefix):
            for entry in page.get("Contents", []):
                key = entry.get("Key")
                if key is not None and key.endswith(suffix):
                    keys.append(key)

        return keys

    async def get_object_bytes(
        self, key: str, target_bucket: str | None = None
    ) -> bytes:
        """Downloads and returns the raw bytes of an S3 object.

        Args:
            key: S3 object key to fetch.
            target_bucket: Optional bucket override. Defaults to default bucket.

        Returns:
            The raw bytes content of the object.
        """
        content, _ = await self.get_object_with_metadata(key, target_bucket)
        return content

    async def get_object_with_metadata(
        self,
        key: str,
        target_bucket: str | None = None,
        *,
        max_bytes: int | None = None,
        admission: AdmittedObject | None = None,
    ) -> tuple[bytes, str | None]:
        """Downloads an S3 object and retrieves its Content-Type metadata.

        Args:
            key: S3 object key to fetch.
            target_bucket: Optional bucket override. Defaults to default bucket.
            max_bytes: Bound the transfer and reject a partial object.
            admission: Require the authorized raw version for scientific input.

        Returns:
            A tuple containing the object bytes and the content type string.
        """
        client = await self._connected_client()
        if admission is not None and (
            max_bytes is None or not 0 < admission.size <= max_bytes
        ):
            raise ValueError("Invalid admitted object size")
        bucket_name = target_bucket or self.bucket
        if max_bytes is None:
            response = await client.get_object(Bucket=bucket_name, Key=key)
        else:
            if max_bytes <= 0:
                raise ValueError("Invalid S3 byte budget")
            response = await client.get_object(
                Bucket=bucket_name, Key=key, Range=f"bytes=0-{max_bytes}"
            )

        try:
            body = response["Body"]
        except KeyError:
            raise TypeError("S3 response is missing its body") from None

        media_type = response.get("ContentType")
        async with body:
            if max_bytes is None:
                return await body.read(), media_type

            size = response.get("ContentLength", max_bytes + 1)
            if not 0 <= size <= max_bytes:
                raise ValueError("S3 byte budget exceeded")
            if admission is not None:
                meta = response.get("Metadata", {})
                if (
                    size != admission.size
                    or (media_type or "").partition(";")[0].strip().lower()
                    != admission.media_type
                    or meta.get("tenant") != admission.tenant
                    or meta.get("ingestion-sha256") != admission.sha256
                    or meta.get("authz-origin") != "gateway"
                    or meta.get("authz-resource") != f"raw:{key}"
                ):
                    raise ValueError("S3 admission mismatch")

            buffer = bytearray()
            while len(buffer) <= size:
                chunk = await body.read(min(65536, size + 1 - len(buffer)))
                if not chunk:
                    break
                buffer.extend(chunk)
            if len(buffer) != size:
                raise ValueError("Incomplete S3 object")

        if admission is not None:
            digest = await asyncio.to_thread(hashlib.sha256, buffer)
            if digest.hexdigest() != admission.sha256:
                raise ValueError("S3 digest mismatch")
        return bytes(buffer), media_type

    async def close(self) -> None:
        """Release the entered SDK context after the owner drains its reads."""
        async with self._lifecycle:
            connection = self._connection
            if connection is None:
                return

            await connection.context.__aexit__(None, None, None)
            self._connection = None
            logger.info("s3_client_connection_closed")
