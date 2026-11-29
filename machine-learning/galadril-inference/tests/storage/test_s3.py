"""Exercise artifact caching against an isolated S3 HTTP endpoint."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Literal

import aioboto3
import pytest
import pytest_asyncio
from galadril_inference.common.exceptions import ArtifactResolutionError
from galadril_inference.storage.s3 import S3Loader
from moto.server import ThreadedMotoServer

if TYPE_CHECKING:
    from types_aiobotocore_s3 import S3Client

_BUCKET = "models"


@dataclass(frozen=True, slots=True)
class S3Fixture:
    """Keep test traffic and placeholder credentials scoped to the emulator."""

    client: S3Client
    endpoint: str

    def loader(self, cache_dir: Path) -> S3Loader:
        """Create a loader wired only to the test endpoint."""
        return S3Loader(
            bucket=_BUCKET,
            cache_dir=cache_dir,
            endpoint_url=self.endpoint,
            aws_access_key="testing",
            aws_secret_key="testing",
        )


@pytest.fixture
def s3_endpoint() -> Iterator[str]:
    """Serve actual HTTP responses so the asynchronous SDK can consume them."""
    server = ThreadedMotoServer(ip_address="127.0.0.1", port=0, verbose=False)
    server.start()
    try:
        host, port = server.get_host_and_port()
        yield f"http://{host}:{port}"
    finally:
        server.stop()


@pytest_asyncio.fixture
async def mock_s3_env(s3_endpoint: str) -> AsyncIterator[S3Fixture]:
    """Seed a version with two files before handing the client to a test."""
    session = aioboto3.Session()
    async with session.client(
        "s3",
        region_name="us-east-1",
        endpoint_url=s3_endpoint,
        aws_access_key_id="testing",
        aws_secret_access_key="testing",
    ) as client:
        await client.create_bucket(Bucket=_BUCKET)
        await client.put_object(
            Bucket=_BUCKET,
            Key="test_model/v1/config.json",
            Body=b'{"type": "mock"}',
        )
        await client.put_object(
            Bucket=_BUCKET,
            Key="test_model/v1/weights.bin",
            Body=b"01010101",
        )
        yield S3Fixture(client, s3_endpoint)


@pytest.mark.asyncio
async def test_s3_loader_upload_and_resolve_nested_artifacts(
    mock_s3_env: S3Fixture,
    tmp_path: Path,
) -> None:
    """Test uploading a nested artifact tree and resolving it back locally."""
    cache_dir = tmp_path / "cache"
    source_dir = tmp_path / "source"
    nested_dir = source_dir / "assets" / "nested"
    nested_dir.mkdir(parents=True)
    (source_dir / "config.json").write_text('{"type": "uploaded"}')
    (nested_dir / "weights.bin").write_bytes(b"01010101")

    loader = mock_s3_env.loader(cache_dir)

    await loader.upload("uploaded_model", "v1", str(source_dir))

    assert await loader.exists("uploaded_model", "v1") is True

    config_response = await mock_s3_env.client.get_object(
        Bucket=_BUCKET,
        Key="uploaded_model/v1/config.json",
    )
    async with config_response["Body"] as stream:
        assert (await stream.read()).decode() == '{"type": "uploaded"}'

    weights_response = await mock_s3_env.client.get_object(
        Bucket=_BUCKET,
        Key="uploaded_model/v1/assets/nested/weights.bin",
    )
    async with weights_response["Body"] as stream:
        assert await stream.read() == b"01010101"

    resolved_path = Path(await loader.resolve("uploaded_model", "v1"))
    assert resolved_path.is_dir()
    assert (resolved_path / "config.json").read_text() == '{"type": "uploaded"}'
    assert (
        resolved_path / "assets" / "nested" / "weights.bin"
    ).read_bytes() == b"01010101"


@pytest.mark.asyncio
async def test_concurrent_resolves_publish_one_complete_artifact(
    mock_s3_env: S3Fixture,
    tmp_path: Path,
) -> None:
    """Concurrent loader instances can share the same disk cache."""
    loaders = [mock_s3_env.loader(tmp_path) for _ in range(4)]

    paths = await asyncio.gather(
        *(loader.resolve("test_model", "v1") for loader in loaders)
    )

    assert len(set(paths)) == 1
    [artifact] = set(paths)
    destination = Path(artifact)
    assert (destination / "weights.bin").read_bytes() == b"01010101"
    assert (destination / "config.json").read_text() == '{"type": "mock"}'
    assert list(destination.parent.iterdir()) == [destination]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "changed_coordinate", ("endpoint", "region", "identity")
)
async def test_s3_cache_partitions_connection_coordinates(
    mock_s3_env: S3Fixture,
    tmp_path: Path,
    changed_coordinate: Literal["endpoint", "region", "identity"],
) -> None:
    primary = mock_s3_env.loader(tmp_path)
    primary_path = Path(await primary.resolve("test_model", "v1"))
    await mock_s3_env.client.put_object(
        Bucket=_BUCKET, Key="test_model/v1/weights.bin", Body=b"changed"
    )

    secondary = S3Loader(
        bucket=_BUCKET,
        cache_dir=tmp_path,
        endpoint_url=(
            mock_s3_env.endpoint.replace("127.0.0.1", "localhost")
            if changed_coordinate == "endpoint"
            else mock_s3_env.endpoint
        ),
        aws_access_key=(
            "another-test-principal"
            if changed_coordinate == "identity"
            else "testing"
        ),
        aws_secret_key="testing",
        aws_region="eu-west-1"
        if changed_coordinate == "region"
        else "us-east-1",
    )
    secondary_path = Path(await secondary.resolve("test_model", "v1"))

    assert primary_path != secondary_path
    assert (primary_path / "weights.bin").read_bytes() == b"01010101"
    assert (secondary_path / "weights.bin").read_bytes() == b"changed"


@pytest.mark.asyncio
async def test_s3_loader_resolve_success(
    mock_s3_env: S3Fixture,
    tmp_path: Path,
) -> None:
    """Test resolving downloads files from S3 and caches them locally."""
    loader = mock_s3_env.loader(tmp_path)

    resolved_path_str = await loader.resolve("test_model", "v1")
    resolved_path = Path(resolved_path_str)

    assert resolved_path.is_dir()
    assert (resolved_path / "config.json").exists()
    assert (resolved_path / "weights.bin").exists()
    assert (resolved_path / "config.json").read_text() == '{"type": "mock"}'


@pytest.mark.asyncio
async def test_s3_loader_resolve_cache_hit(
    mock_s3_env: S3Fixture,
    tmp_path: Path,
) -> None:
    """Test resolving uses the local cache if it is already valid."""
    loader = mock_s3_env.loader(tmp_path)

    path1 = await loader.resolve("test_model", "v1")

    await mock_s3_env.client.delete_object(
        Bucket=_BUCKET, Key="test_model/v1/config.json"
    )
    await mock_s3_env.client.delete_object(
        Bucket=_BUCKET, Key="test_model/v1/weights.bin"
    )

    path2 = await loader.resolve("test_model", "v1")

    assert path1 == path2


@pytest.mark.asyncio
async def test_s3_loader_resolve_raises_when_missing(
    mock_s3_env: S3Fixture,
    tmp_path: Path,
) -> None:
    """Test resolving an unknown model raises an ArtifactResolutionError."""
    loader = mock_s3_env.loader(tmp_path)

    with pytest.raises(ArtifactResolutionError):
        await loader.resolve("missing_model", "v1")


@pytest.mark.asyncio
async def test_s3_loader_exists(
    mock_s3_env: S3Fixture,
    tmp_path: Path,
) -> None:
    """Test existence checking directly queries S3 correctly."""
    loader = mock_s3_env.loader(tmp_path)

    assert await loader.exists("test_model", "v1") is True
    assert await loader.exists("test_model", "v2") is False


@pytest.mark.asyncio
async def test_s3_loader_invalidate_cache(
    mock_s3_env: S3Fixture,
    tmp_path: Path,
) -> None:
    """Test cache invalidation correctly removes the local directory."""
    loader = mock_s3_env.loader(tmp_path)

    resolved_path = Path(await loader.resolve("test_model", "v1"))
    assert resolved_path.exists()

    await loader.invalidate_cache("test_model", "v1")
    assert not resolved_path.exists()


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "--import-mode=importlib"]))
