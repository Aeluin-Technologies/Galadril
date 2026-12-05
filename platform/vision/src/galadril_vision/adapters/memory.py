"""Derived HippoRAG2 memory is anchored to ESKG rather than creating new authority."""

from __future__ import annotations

import asyncio
import hashlib
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, cast

import httpx
import orjson
from galadril_ontology import (
    GolDenied,
    GolEffect,
    GolLease,
    active_gol_lease,
    protected_gol_effects,
    scoped_instance_id,
)
from galadril_pipeline.config import PipelineStep
from galadril_pipeline.events import PipelineCommand
from opentelemetry import trace
from opentelemetry.trace import Status, StatusCode
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    FiniteFloat,
    JsonValue,
    TypeAdapter,
)
from structlog.stdlib import get_logger

from galadril_vision.application.errors import CommandProcessingError
from galadril_vision.common.config import VisionConfig
from galadril_vision.compute.helpers import (
    extract_inline_text,
    source_metadata,
)
from galadril_vision.compute.tasks import PostgresRuntimeState, get_pg_stores

logger = get_logger(__name__)
_OBJECT = TypeAdapter(dict[str, JsonValue])
_ID = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
_HTTP_IDLE_SECONDS = 5.0


class Contract(BaseModel):
    model_config = ConfigDict(
        extra="forbid", frozen=True, hide_input_in_errors=True
    )


class Fact(Contract):
    subject: str = Field(min_length=1, max_length=256)
    predicate: str = Field(min_length=1, max_length=256)
    object: str = Field(min_length=1, max_length=256)


class PassageFacts(Contract):
    id: _ID
    facts: tuple[Fact, ...] = Field(default=(), max_length=8)


class Extracted(Contract):
    passages: tuple[PassageFacts, ...] = Field(max_length=8)
    warnings: tuple[str, ...] = Field(default=(), max_length=8)


class Embedded(Contract):
    profile_id: _ID
    vectors: tuple[
        Annotated[
            tuple[FiniteFloat, ...], Field(min_length=1, max_length=4096)
        ],
        ...,
    ] = Field(min_length=1, max_length=32)


type _PassageFeatures = tuple[str, tuple[Fact, ...], str, tuple[float, ...]]


@dataclass(frozen=True, slots=True)
class _EvidenceSource:
    record_id: str
    event_time: datetime
    raw: dict[str, JsonValue]

    @classmethod
    def parse(cls, record_input: object) -> _EvidenceSource:
        record = _OBJECT.validate_python(record_input)
        raw = _OBJECT.validate_python(record.get("raw_payload"))
        record_id = record.get("record_id")
        if (
            not isinstance(record_id, str)
            or not record_id
            or len(record_id) > 252
        ):
            raise ValueError("Invalid evidence record identity")

        timestamp = record.get("timestamp")
        if not isinstance(timestamp, str):
            raise ValueError("Missing evidence timestamp")
        event_time = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
        if event_time.tzinfo is None:
            raise ValueError("Evidence timestamp must include its timezone")

        return cls(record_id=record_id, event_time=event_time, raw=raw)


def evidence_units(
    tenant: str, record: str, raw: dict[str, JsonValue]
) -> list[dict[str, str]]:
    """Split source evidence into passages with stable, tenant-scoped IDs.

    Raises:
        ValueError: The evidence is missing or exceeds the ingestion limit.
    """
    content = extract_inline_text(raw)
    if not content or len(content) > 262144 or len(content.encode()) > 1048576:
        raise ValueError("Evidence text is unavailable or exceeds limit")
    metadata = source_metadata(raw)
    headers = "\n".join(
        f"{key}: {metadata[key]}"
        for key in ("subject", "sender", "recipients", "date")
        if key in metadata
    )
    text = (headers + "\n\n" + content) if headers else content
    if len(text) > 262144:
        raise ValueError("Evidence text exceeds limit")
    units: list[dict[str, str]] = []
    for start in range(0, len(text), 2048):
        passage = text[start : start + 2048]
        identifier = hashlib.sha256(
            f"{tenant}\0{record}\0{start}\0{passage}".encode()
        ).hexdigest()
        units.append({"id": identifier, "text": passage})
    return units


class MemorySink:
    """Keeps Scribe connections actor-local and releases idle connection pools."""

    __slots__ = (
        "_borrowed_http",
        "_config",
        "_http_users",
        "_idle_http_close",
        "_owned_http",
        "_state",
    )

    def __init__(
        self, config: VisionConfig, *, http: httpx.AsyncClient | None = None
    ) -> None:
        """Store settings before the worker owns any network transport.

        Args:
            config: Published route and connector configuration.
            http: Optional borrowed client. The caller owns its lifetime.
        """
        self._config = config
        self._borrowed_http = http
        self._owned_http: httpx.AsyncClient | None = None
        self._http_users = 0
        self._idle_http_close: asyncio.Task[None] | None = None
        self._state = PostgresRuntimeState()

    @asynccontextmanager
    async def _inference_client(self) -> AsyncGenerator[httpx.AsyncClient]:
        if self._borrowed_http is not None:
            yield self._borrowed_http
            return

        # A sleeping close can be cancelled. Once it begins closing sockets,
        # wait for it without transferring cancellation to the owned task.
        while (closing := self._idle_http_close) is not None:
            if self._owned_http is not None:
                closing.cancel()
                self._idle_http_close = None
                break
            await asyncio.shield(closing)

        if self._owned_http is None:
            self._owned_http = httpx.AsyncClient(
                timeout=httpx.Timeout(120), follow_redirects=False
            )
        client = self._owned_http
        self._http_users += 1
        try:
            yield client
        finally:
            self._http_users -= 1
            if self._http_users == 0:
                self._idle_http_close = asyncio.create_task(
                    self._close_inference_client(client)
                )

    async def _close_inference_client(self, client: httpx.AsyncClient) -> None:
        await asyncio.sleep(_HTTP_IDLE_SECONDS)
        self._owned_http = None
        try:
            await client.aclose()
        except Exception as error:
            logger.warning(
                "pipeline.memory.transport_close_failed",
                error_type=type(error).__name__,
            )
        finally:
            self._idle_http_close = None

    async def _operation(
        self,
        http: httpx.AsyncClient,
        operation: str,
        payload: dict[str, JsonValue],
    ) -> bytes:
        endpoint = self._config.connectors.scribe_endpoint.rstrip("/")
        async with http.stream(
            "POST", f"{endpoint}/documents/{operation}", json=payload
        ) as response:
            response.raise_for_status()
            body = bytearray()
            async for chunk in response.aiter_bytes():
                if len(body) + len(chunk) > 2097152:
                    raise ValueError(
                        "Evidence inference response exceeds limit"
                    )
                body.extend(chunk)
            return bytes(body)

    async def execute(
        self, command: PipelineCommand, step: PipelineStep
    ) -> dict[str, JsonValue]:
        """Commit only complete bound extraction; the ESKG branch owns visibility grants."""
        with trace.get_tracer(__name__).start_as_current_span(
            "pipeline.memory.index",
            record_exception=False,
            set_status_on_exception=False,
        ) as span:
            try:
                return await self._index(command, step)
            except Exception as error:
                span.set_status(
                    Status(StatusCode.ERROR, "evidence_indexing_failed")
                )
                logger.warning(
                    "pipeline.memory.unavailable",
                    error_type=type(error).__name__,
                )
                raise CommandProcessingError(
                    "Evidence indexing unavailable"
                ) from None

    async def _extract_features(
        self, ontology: GolLease, tenant_id: str, units: list[dict[str, str]]
    ) -> list[_PassageFeatures]:
        """Collect and correlate every passage before any persistence begins."""
        features: list[_PassageFeatures] = []

        transfers = tuple(
            GolEffect(
                operation="transfer",
                target=symbol.key,
                destination="llm",
                purpose="extraction",
            )
            for symbol in ontology.symbols
        )
        async with (
            protected_gol_effects(transfers, tenant_id=tenant_id),
            self._inference_client() as http,
        ):
            projection = ontology.projection().model_dump(mode="json")
            for start in range(0, len(units), 8):
                batch = units[start : start + 8]
                extracted = Extracted.model_validate_json(
                    await self._operation(
                        http,
                        "extract",
                        {
                            "passages": cast(list[JsonValue], batch),
                            "ontology": projection,
                        },
                    )
                )
                facts = {
                    passage.id: passage.facts for passage in extracted.passages
                }
                if len(extracted.passages) != len(batch) or set(facts) != {
                    unit["id"] for unit in batch
                }:
                    raise ValueError("Evidence inference source mismatch")

                embedded = Embedded.model_validate_json(
                    await self._operation(
                        http,
                        "embed",
                        {"texts": [unit["text"] for unit in batch]},
                    )
                )
                if len(embedded.vectors) != len(batch):
                    raise ValueError("Evidence inference source mismatch")

                features.extend(
                    (unit["id"], facts[unit["id"]], embedded.profile_id, vector)
                    for unit, vector in zip(
                        batch, embedded.vectors, strict=True
                    )
                )
        return features

    async def _index(
        self, command: PipelineCommand, step: PipelineStep
    ) -> dict[str, JsonValue]:
        """Index a complete source under one admitted write scope."""
        source = _EvidenceSource.parse(command.payload.get("record"))
        ontology = active_gol_lease()
        if ontology is not None and ontology.tenant_id != command.tenant_id:
            raise ValueError("Evidence ontology tenant mismatch")
        if ontology is None or not ontology.symbols:
            raise GolDenied(
                "Evidence processing requires an admitted GOL calculation"
            )
        parameters = step.params.model_extra or {}
        derived_target = parameters.get("gol_derived_symbol_key")
        derived_symbol = (
            ontology.symbol(derived_target)
            if isinstance(derived_target, str)
            else None
        )
        if derived_symbol is None:
            raise GolDenied(
                "Evidence indexing requires an explicit derived GOL target"
            )
        derived_target = derived_symbol.key

        if step.origin is None:
            pipeline = self._config.ontology_pipeline_id
            revision = self._config.runtime_revision_id
        else:
            pipeline = step.origin.pipeline_id
            revision = step.origin.revision_id
        if not pipeline or not revision:
            raise ValueError("Evidence requires a published pipeline revision")

        units = evidence_units(command.tenant_id, source.record_id, source.raw)
        features = await self._extract_features(
            ontology, command.tenant_id, units
        )

        unit_ids = {
            unit["id"]: scoped_instance_id("memory:" + unit["id"])
            for unit in units
        }
        values: tuple[dict[str, JsonValue], ...] = tuple(
            {
                "source_id": source.record_id,
                "facts": [
                    {
                        "subject": fact.subject,
                        "predicate": fact.predicate,
                        "object": fact.object,
                    }
                    for fact in facts
                ],
            }
            for _, facts, _, _ in features
        )
        writes = tuple(
            GolEffect(
                operation="write",
                target=derived_target,
                destination="eskg",
                purpose="persistence",
                proposal=value,
                instanceId=unit_ids[unit_id],
            )
            for (unit_id, _, _, _), value in zip(features, values, strict=True)
        )
        async with protected_gol_effects(
            writes, tenant_id=command.tenant_id
        ) as receipts:
            unit_proofs: dict[str, dict[str, JsonValue]] = {}
            for (unit_id, _, _, _), value, receipt in zip(
                features, values, receipts, strict=True
            ):
                if not receipt:
                    raise GolDenied("Evidence effect receipt unavailable")
                unit_proofs[unit_id] = {
                    "gol_value": value,
                    "gol_receipt": receipt,
                    "gol_instance_id": unit_ids[unit_id],
                }
            metadata = source_metadata(source.raw)
            metadata["gol_provenance"] = {
                "ontology_id": derived_symbol.key.partition("::")[0],
                "ontology_version": derived_symbol.version,
                "source_revision": ontology.source_revision,
                "generation_id": ontology.generation_id,
                "symbol_key": derived_target,
                "context_id": ontology.context_id,
            }
            checksum = hashlib.sha256(orjson.dumps(source.raw)).hexdigest()
            event_id = scoped_instance_id(f"evt_{source.record_id}")

            # PostgreSQL requires a hex digest. Preserve the original GOL
            # instance separately so its receipt can be verified on reads.
            rows = [
                (
                    command.tenant_id,
                    source.record_id,
                    hashlib.sha256(unit_ids[unit["id"]].encode()).hexdigest(),
                    event_id,
                    source.event_time,
                    checksum,
                    unit["text"],
                    orjson.dumps(
                        {**metadata, **unit_proofs[unit["id"]]}
                    ).decode(),
                    orjson.dumps(value["facts"]).decode(),
                    profile,
                    list(vector),
                    pipeline,
                    revision,
                )
                for unit, (_, _, profile, vector), value in zip(
                    units, features, values, strict=True
                )
            ]
            client, _, _ = await get_pg_stores(
                self._config.postgres, self._state
            )
            async with client.tenant_connection(
                command.tenant_id
            ) as connection:
                async with connection.cursor() as cursor:
                    await cursor.executemany(
                        """
                        INSERT INTO pipeline_evidence(tenant_id,source_id,unit_id,event_id,event_time,checksum,text,metadata,facts,profile_id,embedding,pipeline_id,revision_id)
                        VALUES(%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s::jsonb,%s,%s,%s,%s)
                        ON CONFLICT(tenant_id,source_id,unit_id) DO UPDATE SET
                          checksum=EXCLUDED.checksum,text=EXCLUDED.text,metadata=EXCLUDED.metadata,
                          facts=EXCLUDED.facts,profile_id=EXCLUDED.profile_id,embedding=EXCLUDED.embedding,
                          pipeline_id=EXCLUDED.pipeline_id,revision_id=EXCLUDED.revision_id,updated_at=now()
                    """,
                        rows,
                    )
            logger.info("pipeline.memory.indexed", units=len(rows))
            return {**command.payload, "indexed_units": len(rows)}
