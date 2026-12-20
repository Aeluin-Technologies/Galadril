"""Characterize the real Avro boundary and its opaque Gateway grant."""

from __future__ import annotations

import hashlib
import sys
from importlib import import_module
from io import BytesIO
from typing import Protocol, runtime_checkable

import pytest
from assertions import require_mapping
from clients import TENANT_ID, UPLOADER_ID
from pydantic import JsonValue
from vision_kafka_input import (
    encode_text_frame,
    source_authorization,
    text_record,
    text_schema,
)

_KEY = (
    f"{TENANT_ID}/raw/default/0123456789abcdef0123456789abcdef/e2e-retail-0.txt"
)


@runtime_checkable
class _AvroReader(Protocol):
    def schemaless_reader(
        self, stream: BytesIO, schema: dict[str, JsonValue], /
    ) -> object: ...


def _metadata() -> dict[str, str]:
    return {
        "tenant": TENANT_ID,
        "owner": UPLOADER_ID,
        "authz-origin": "gateway",
        "authz-permission": "ingest",
        "authz-resource": f"raw:{_KEY}",
        "authz-issuer": "https://identity.example",
        "authz-delegation-id": "fixture-delegation",
        "authz-gol-admission": "fixture-proof",
    }


def test_text_uses_published_avro_and_stable_observation() -> None:
    """A text record keeps its authority, origin and immutable object identity."""
    authorization = source_authorization(_KEY, _metadata())
    record = text_record(
        _KEY,
        text="Café",
        etag='"abc"',
        timestamp=1_725_000_000_000,
        authz=authorization,
    )
    later = text_record(
        _KEY,
        text="Café",
        etag="abc",
        timestamp=1_725_000_000_001,
        authz=authorization,
    )
    updated = text_record(
        _KEY,
        text="Café",
        etag="def",
        timestamp=1_725_000_000_002,
        authz=authorization,
    )
    assert record["id"] == later["id"] != updated["id"]

    schema = text_schema()
    header = b"\x00\x00\x00\x00\x01"
    framed = encode_text_frame(header, schema, record)
    assert framed.startswith(header)
    codec = import_module("fastavro")
    assert isinstance(codec, _AvroReader)
    with BytesIO(framed[len(header) :]) as buffer:
        decoded = require_mapping(
            codec.schemaless_reader(buffer, schema), "Avro text"
        )
    assert decoded["authz"] == authorization
    assert decoded["storage_path"] == f"s3://lake/{_KEY}"
    assert decoded["content"] == "Café"
    observation = require_mapping(decoded["observation"], "observation")
    payload = require_mapping(observation["payload"], "payload")
    assert payload["size_bytes"] == 5
    assert payload["hash_algorithm"] == "SHA256"
    assert (
        payload["content_hash"] == hashlib.sha256("Café".encode()).hexdigest()
    )
    lineage = require_mapping(observation["lineage"], "lineage")
    assert lineage["idempotency_key"] == decoded["id"]


@pytest.mark.parametrize(
    "field",
    [
        "tenant",
        "owner",
        "authz-resource",
        "authz-origin",
        "authz-gol-admission",
    ],
)
def test_incomplete_or_misaddressed_grant_cannot_be_published(
    field: str,
) -> None:
    """The fixture requires the Gateway proof and the exact tenant/object scope."""
    metadata = _metadata()
    del metadata[field]
    with pytest.raises(ValueError, match="Gateway upload authorization"):
        source_authorization(_KEY, metadata)


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, *sys.argv[1:]]))
