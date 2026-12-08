"""Publish Gateway-authorized retail evidence to the isolated Vision broker."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncGenerator, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from importlib import import_module
from io import BytesIO
from typing import Protocol, runtime_checkable
from uuid import NAMESPACE_URL, uuid5

import httpx
from assertions import require_mapping, require_sequence
from clients import PIPELINE_ID, TENANT_ID, UPLOADER_ID, read_s3_object
from confluent_kafka import KafkaError, KafkaException, Producer
from confluent_kafka import Message as KafkaMessage
from empirical_data import RetailRow
from environment import runfile
from gateway_scenario import GatewayScenario
from pipeline_definition import pipeline_fixture
from pipeline_ingestion import upload_fixture_text
from pydantic import JsonValue, TypeAdapter

MODEL_NAME = "e2e_siglip2"
SCIENTIFIC_MODEL_NAME = "siglip2"
MODEL_VERSION = "2.1.0"
MODEL_DIMENSIONS = 768
_RAW_TOPIC = "e2e.raw"
_SCHEMA_SUBJECT = "com.galadril.raw.Text"
_SCHEMA_REGISTRY = "http://127.0.0.1:18081"
_BROKERS = "127.0.0.1:19092"
_OBJECT = TypeAdapter(dict[str, JsonValue])


def kafka_pipeline_fixture() -> dict[str, object]:
    """Use published GOL resolution and persistence with a real CPU encoder."""
    definition = pipeline_fixture(TENANT_ID, PIPELINE_ID)
    sources = [
        require_mapping(source, "source")
        for source in require_sequence(definition["sources"], "sources")
    ]
    steps = [
        require_mapping(step, "step")
        for step in require_sequence(definition["pipeline"], "pipeline steps")
    ]
    (text_source,) = (
        source for source in sources if source["id"] == "e2e_text"
    )
    text_source["match_pattern"] = (
        rf"^{TENANT_ID}/raw/default/[a-f0-9]{{32}}/e2e-retail-[0-9]+\.txt$"
    )
    (inference,) = (step for step in steps if step["step"] == "infer")
    inference["model"] = MODEL_NAME
    del inference["artifact_path"]
    params = require_mapping(inference["params"], "inference parameters")
    inference["params"] = {**params, "action": "embed_text"}
    return {
        **definition,
        "sources": [text_source],
        "pipeline": [
            step
            for step in steps
            if step["step"] in ("infer", "resolve", "sink")
        ],
    }


def text_schema() -> dict[str, JsonValue]:
    """Inline the same named dependencies that Intake registers for Text."""
    dependencies: dict[str, JsonValue] = {
        name: _OBJECT.validate_json(
            runfile(f"schemas/avro/{file}").read_bytes()
        )
        for name, file in (
            ("com.galadril.auth.Authz", "authz.avsc"),
            (
                "com.galadril.observation.ObservationContext",
                "observation_context.avsc",
            ),
        )
    }
    text = _OBJECT.validate_json(runfile("schemas/avro/text.avsc").read_bytes())
    fields = text.get("fields")
    if not isinstance(fields, list):
        raise ValueError("Text Avro fields are missing")
    for spec in fields:
        if isinstance(spec, dict) and isinstance(
            alternatives := spec.get("type"), list
        ):
            spec["type"] = [
                dependencies.pop(branch, branch)
                if isinstance(branch, str)
                else branch
                for branch in alternatives
            ]
    if dependencies:
        raise ValueError("Text Avro dependencies changed")
    return text


async def _register_schema(schema: dict[str, JsonValue]) -> bytes:
    async with httpx.AsyncClient(
        base_url=_SCHEMA_REGISTRY, timeout=10.0
    ) as client:
        response = await client.post(
            f"/subjects/{_SCHEMA_SUBJECT}/versions",
            json={"schema": json.dumps(schema, separators=(",", ":"))},
        )
        response.raise_for_status()
    document = _OBJECT.validate_json(response.content)
    registry_id = document.get("id")
    if type(registry_id) is not int or not 0 < registry_id < 2**32:
        raise ValueError("Schema Registry returned an invalid Text identifier")
    return b"\x00" + registry_id.to_bytes(4, "big")


def source_authorization(
    key: str, metadata: Mapping[str, str]
) -> dict[str, JsonValue]:
    """Project trusted Gateway metadata into the isolated broker wire schema."""
    resource = f"raw:{key}"
    required = {
        "tenant": TENANT_ID,
        "owner": UPLOADER_ID,
        "authz-origin": "gateway",
        "authz-permission": "ingest",
        "authz-resource": resource,
    }
    if (
        not key.startswith(f"{TENANT_ID}/raw/default/")
        or any(metadata.get(name) != value for name, value in required.items())
        or metadata.get("viewer")
    ):
        raise ValueError("Unexpected Gateway upload authorization scope")
    issuer = metadata.get("authz-issuer")
    delegation = metadata.get("authz-delegation-id")
    admission = metadata.get("authz-gol-admission")
    if not issuer or not delegation or not admission:
        raise ValueError("Gateway upload authorization is incomplete")
    return {
        "tenant": TENANT_ID,
        "tuples": [
            {
                "resource": resource,
                "relation": "parent",
                "subject": f"tenant:{TENANT_ID}",
            },
            {
                "resource": resource,
                "relation": "owner",
                "subject": f"user:{UPLOADER_ID}",
            },
        ],
        "source_principal": "service:intake",
        "execution_identity": "service:intake",
        "initiating_actor": UPLOADER_ID,
        "authentication_provenance": issuer,
        "delegation_id": delegation,
        "requested_permission": "materialize",
        "requested_resource": resource,
        "gol_admission": admission,
    }


def _retail_text(row: RetailRow) -> str:
    return (
        f"Invoice {row.invoice_no} includes {row.quantity} units of "
        f"{row.description} ({row.stock_code}) at {row.unit_price:.2f} each. "
        f"Date: {row.invoice_date}. Country: {row.country}."
    )


def _stable_id(kind: str, identity: str) -> str:
    return str(uuid5(NAMESPACE_URL, f"{kind}:{identity}"))


def text_record(
    key: str,
    *,
    text: str,
    etag: str,
    timestamp: int,
    authz: dict[str, JsonValue],
) -> dict[str, JsonValue]:
    """Attach the observation identity and metadata for this object version."""
    path = f"s3://lake/{key}"
    fingerprint = etag.strip('"')
    if not fingerprint:
        raise ValueError(
            "Gateway-promoted object has an empty storage fingerprint"
        )
    version = f"{path}#{fingerprint}"
    source_id = _stable_id("source-object", version)
    record_id = _stable_id("observation", f"{source_id}:0")
    return {
        "id": record_id,
        "timestamp": timestamp,
        "ingested_at": timestamp,
        "storage_path": path,
        "source": "e2e_text",
        "authz": authz,
        "observation": {
            "observation_id": record_id,
            "source": {
                "source_id": "e2e_text",
                "source_kind": "e2e_fixture",
                "original_filename": key,
                "bucket": "lake",
                "object_key": key,
            },
            "input_type": "TEXT",
            "event_time": timestamp,
            "ingestion_time": timestamp,
            "payload": {
                "uri": path,
                "media_type": "text/plain",
                "size_bytes": len(text.encode()),
                "content_hash": fingerprint,
                "hash_algorithm": "S3_ETAG",
                "encoding": "utf-8",
            },
            "quality": {
                "attributes": {
                    "event_time_source": "ingestion_fallback",
                    "content_hash_semantics": "storage_fingerprint",
                }
            },
            "lineage": {
                "ingestion_id": _stable_id("ingestion", version),
                "source_event_id": _stable_id(
                    "source-event", f"s3:ObjectCreated:Copy:{version}"
                ),
                "correlation_id": source_id,
                "schema_version": "3.0.0",
                "idempotency_key": record_id,
            },
            "fragment_id": "row:0",
            "concurrent_group_id": source_id,
        },
        "content": text,
        "encoding": "utf-8",
    }


@runtime_checkable
class _AvroWriter(Protocol):
    def schemaless_writer(
        self,
        stream: BytesIO,
        schema: dict[str, JsonValue],
        record: dict[str, JsonValue],
        /,
    ) -> None: ...


def encode_text_frame(
    header: bytes, schema: dict[str, JsonValue], record: dict[str, JsonValue]
) -> bytes:
    """Frame the Avro record without exposing its grant in encoder errors."""
    codec = import_module("fastavro")
    if not isinstance(codec, _AvroWriter):
        raise RuntimeError("Avro writer unavailable")
    with BytesIO() as data:
        data.write(header)
        try:
            codec.schemaless_writer(data, schema, record)
        except (TypeError, ValueError, OverflowError) as error:
            raise ValueError(
                f"Gateway grant cannot be encoded ({type(error).__name__})"
            ) from None
        return data.getvalue()


@dataclass(frozen=True, slots=True)
class PreparedKafkaInput:
    """One exact broker frame carrying a private Gateway-issued admission."""

    source_key: str
    frame: bytes = field(repr=False)


@dataclass(frozen=True, slots=True)
class KafkaInputFixture:
    """Produce evidence on the isolated broker under one published revision."""

    scenario: GatewayScenario
    schema: dict[str, JsonValue]
    frame_header: bytes
    revision: str
    producer: Producer

    async def prepare(self, ordinal: int, row: RetailRow) -> PreparedKafkaInput:
        """Promote real source bytes and encode the resulting Gateway grant."""
        if ordinal < 0:
            raise ValueError("Retail input ordinal must be nonnegative")
        text = _retail_text(row)
        source_key = await upload_fixture_text(
            self.scenario, text.encode(), f"e2e-retail-{ordinal}.txt"
        )
        evidence = await read_s3_object(source_key)
        if (
            evidence is None
            or evidence.etag is None
            or evidence.tags != {"tenant": TENANT_ID, "owner": UPLOADER_ID}
        ):
            raise ValueError("Gateway did not promote the authenticated source")
        record = text_record(
            source_key,
            text=text,
            etag=evidence.etag,
            timestamp=int(datetime.now(UTC).timestamp() * 1000),
            authz=source_authorization(source_key, evidence.metadata),
        )
        return PreparedKafkaInput(
            source_key,
            encode_text_frame(self.frame_header, self.schema, record),
        )

    async def send(self, prepared: PreparedKafkaInput) -> str:
        """Wait for the broker acknowledgement without flushing peer messages."""
        loop = asyncio.get_running_loop()
        delivered: asyncio.Future[None] = loop.create_future()

        def finish(error: KafkaError | None) -> None:
            if delivered.done():
                return
            if error is None:
                delivered.set_result(None)
            else:
                delivered.set_exception(KafkaException(error))

        def on_delivery(error: KafkaError | None, _: KafkaMessage) -> None:
            loop.call_soon_threadsafe(finish, error)

        self.producer.produce(
            _RAW_TOPIC,
            value=prepared.frame,
            key=prepared.source_key.encode(),
            headers={
                "galadril-tenant-id": TENANT_ID,
                "galadril-pipeline-id": PIPELINE_ID,
                "galadril-pipeline-revision": self.revision,
            },
            on_delivery=on_delivery,
        )
        await delivered
        return prepared.source_key


@asynccontextmanager
async def prepare_kafka_input(
    scenario: GatewayScenario, revision: str
) -> AsyncGenerator[KafkaInputFixture]:
    """Keep the registered Avro producer and its acknowledgement loop alive."""
    schema = text_schema()
    header = await _register_schema(schema)
    producer = Producer(
        {
            "bootstrap.servers": _BROKERS,
            "acks": "all",
            "enable.idempotence": True,
            "delivery.timeout.ms": 10_000,
        }
    )
    stopped = asyncio.Event()

    async def poll_delivery() -> None:
        while not stopped.is_set():
            await asyncio.to_thread(producer.poll, 0.05)

    async with asyncio.TaskGroup() as tasks:
        tasks.create_task(poll_delivery())
        try:
            yield KafkaInputFixture(
                scenario, schema, header, revision, producer
            )
        finally:
            stopped.set()
