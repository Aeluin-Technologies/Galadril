"""Stage one checksum-pinned scientific model through each runtime's store."""

from __future__ import annotations

from collections.abc import Mapping
from contextlib import AbstractAsyncContextManager
from importlib import import_module
from pathlib import Path
from typing import Protocol, runtime_checkable

from vision_kafka_input import MODEL_NAME, MODEL_VERSION

_ARTIFACTS: Mapping[str, str] = {
    "config": "config.json",
    "preprocessor": "preprocessor_config.json",
    "special_tokens": "special_tokens_map.json",
    "tokenizer_json": "tokenizer.json",
    "tokenizer_model": "tokenizer.model",
    "tokenizer_config": "tokenizer_config.json",
    "text": "onnx/text_model_int8.onnx",
    "vision": "onnx/vision_model_int8.onnx",
}


@runtime_checkable
class _Runfiles(Protocol):
    def Rlocation(self, path: str, /) -> str | None: ...


@runtime_checkable
class _RunfilesModule(Protocol):
    def Create(self) -> object: ...


def pinned_model_files() -> dict[str, Path]:
    """Resolve the same Bazel-verified artifact files used by the Kafka fixture."""
    module = import_module("python.runfiles.runfiles")
    if not isinstance(module, _RunfilesModule):
        raise RuntimeError("Bazel runfiles library unavailable")
    assets = module.Create()
    if not isinstance(assets, _Runfiles):
        raise FileNotFoundError(
            "Missing Bazel runfiles for the pinned Vision model"
        )
    paths: dict[str, Path] = {}
    for label, relative in _ARTIFACTS.items():
        name = f"vision_bench_siglip2_{label}/file/{Path(relative).name}"
        location = assets.Rlocation(name)
        if location is None or not (path := Path(location)).is_file():
            raise FileNotFoundError(f"Pinned Vision model lacks {relative}")
        paths[relative] = path
    return paths


class _ModelStore(Protocol):
    async def upload_file(
        self, file: str, bucket: str, key: str, /
    ) -> None: ...


class _S3Session(Protocol):
    def client(
        self,
        service: str,
        /,
        *,
        endpoint_url: str,
        aws_access_key_id: str,
        aws_secret_access_key: str,
        region_name: str,
    ) -> AbstractAsyncContextManager[_ModelStore]: ...


@runtime_checkable
class _S3Module(Protocol):
    def Session(self) -> _S3Session: ...


async def stage_kafka_model() -> None:
    """Publish the same locally verified weights to the isolated S3 model store."""
    files = pinned_model_files()
    module = import_module("aioboto3")
    if not isinstance(module, _S3Module):
        raise RuntimeError("S3 model staging client unavailable")
    session = module.Session()
    async with session.client(
        "s3",
        endpoint_url="http://127.0.0.1:19000",
        aws_access_key_id="minioadmin",
        aws_secret_access_key="minioadmin",
        region_name="us-east-1",
    ) as store:
        for relative, local_path in files.items():
            await store.upload_file(
                str(local_path),
                "models",
                f"{MODEL_NAME}/{MODEL_VERSION}/{relative}",
            )
