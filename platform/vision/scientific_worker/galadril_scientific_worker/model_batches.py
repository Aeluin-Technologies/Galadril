"""Reindex one admitted document batch with Ray Data and one leased actor."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable, Iterator
from importlib import import_module
from typing import Protocol, runtime_checkable

from galadril_pipeline.model_contracts import (
    EmbeddingInput,
    EmbeddingOutput,
    Vector,
)
from pydantic import BaseModel, ConfigDict, Field

from .model_actor import LocalCall

_BATCH = 8


class _ArrowTable(Protocol):
    def to_pylist(self) -> list[dict[str, object]]: ...


class _Dataset(Protocol):
    def iter_batches(
        self, *, batch_size: int, batch_format: str, prefetch_batches: int
    ) -> Iterable[_ArrowTable]: ...


@runtime_checkable
class _RayData(Protocol):
    def from_items(
        self, items: list[dict[str, object]], *, override_num_blocks: int
    ) -> _Dataset: ...


class _Source(BaseModel):
    model_config = ConfigDict(
        strict=True, extra="forbid", hide_input_in_errors=True
    )
    position: int
    text: str
    image: str | None


class _Receipt(BaseModel):
    model_config = ConfigDict(
        strict=True, extra="forbid", hide_input_in_errors=True
    )
    output: EmbeddingOutput
    usage: dict[str, int] = Field(max_length=1)


def _slices(body: EmbeddingInput) -> Iterator[EmbeddingInput]:
    sdk = import_module("ray.data")
    if not isinstance(sdk, _RayData):
        raise TypeError("Ray Data unavailable")
    rows: list[dict[str, object]] = [
        {
            "position": index,
            "text": text,
            "image": body.images[index] if body.images else None,
        }
        for index, text in enumerate(body.texts)
    ]
    dataset = sdk.from_items(
        rows, override_num_blocks=(len(rows) + _BATCH - 1) // _BATCH
    )
    start = 0
    for table in dataset.iter_batches(
        batch_size=_BATCH, batch_format="pyarrow", prefetch_batches=0
    ):
        block = table.to_pylist()
        end = start + len(block)
        if not 1 <= len(block) <= _BATCH or rows[start:end] != block:
            raise ValueError("Invalid Arrow model batch")
        records = tuple(_Source.model_validate(row) for row in block)
        yield EmbeddingInput(
            texts=tuple(row.text for row in records),
            images=tuple(row.image for row in records) if body.images else (),
            execution_id=body.execution_id,
            purpose=body.purpose,
        )
        start = end
    if start != len(rows):
        raise ValueError("Incomplete Arrow model batch")


def dispatch(call: LocalCall, run: Callable[[LocalCall], bytes]) -> bytes:
    """Stream ordered index slices with no additional inference tasks or retries.

    The caller holds the actor lease throughout. Only aligned source columns
    enter Ray Data. The plan stays with the driver until native dispatch.
    """
    body = call.input
    if (
        not isinstance(body, EmbeddingInput)
        or body.query
        or len(body.texts) < 2
    ):
        return run(call)
    profile = call.plan.embedding_profile
    if profile is None:
        raise ValueError("Missing index profile")
    vectors: list[Vector] = []
    tokens: int | None = 0
    for part in _slices(body):
        payload = LocalCall(
            tenant=call.tenant,
            capability=call.capability,
            slot=call.slot,
            plan=call.plan,
            input=part,
        )
        result = _Receipt.model_validate_json(run(payload))
        result.output.verify(part)
        if result.output.encoder != profile.index:
            raise ValueError("Unexpected batch encoder")
        vectors.extend(result.output.vectors)
        count = result.usage.get("total_tokens")
        tokens = (
            tokens + count if tokens is not None and count is not None else None
        )
    output = EmbeddingOutput(
        vectors=tuple(vectors),
        profile_id=profile.index.execution_id,
        encoder=profile.index,
    )
    output.verify(body)
    return json.dumps(
        {
            "output": output.model_dump(mode="json", exclude_none=True),
            "usage": {"total_tokens": tokens} if tokens is not None else {},
        },
        allow_nan=False,
    ).encode()
