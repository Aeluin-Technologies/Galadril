"""AuthZ outbox flusher (Postgres -> SpiceDB)."""

from __future__ import annotations

import asyncio
import base64
import random
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import cast

import orjson
from galadril_vision.common.config import (
    KafkaConnectorConfig,
    SpiceDBConnectorConfig,
)
from galadril_vision.common.exceptions import TenantIsolationError
from galadril_vision.common.types import normalize_tenant_id
from galadril_vision.connectors.authz.spicedb import AuthzTuple, SpiceDBWriter
from galadril_vision.connectors.kafka.producer import (
    KafkaJsonProducer,
    resolve_authz_dlq_topic,
)
from psycopg import AsyncConnection, OperationalError
from psycopg.rows import TupleRow
from pydantic import JsonValue, TypeAdapter
from structlog.stdlib import get_logger

logger = get_logger(__name__)
_JSON_VALUE: TypeAdapter[JsonValue] = TypeAdapter(JsonValue)
_CLAIM_ROW = TypeAdapter(tuple[int, str, str, object, int, str])

_OUTBOX_LEASE_SECONDS = 30.0
_SPICEDB_WRITE_SECONDS = 10.0


@dataclass(frozen=True, slots=True)
class OutboxRow:
    """Payload and identity of a leased PostgreSQL row version."""

    id: int
    tenant_id: str
    object_id: str
    tuples: list[AuthzTuple]
    attempts: int
    version: str
    lease_until: datetime


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _compute_backoff(*, base_ms: int, max_ms: int, attempt: int) -> int:
    exp = min(max(attempt, 0), 30)
    delay_ms = min(max_ms, base_ms * (1 << exp))
    return random.randint(0, delay_ms)


class AuthzOutboxFlusher:
    """Flushes authz_outbox rows to SpiceDB."""

    def __init__(
        self,
        *,
        spicedb_cfg: SpiceDBConnectorConfig,
        kafka_cfg: KafkaConnectorConfig,
        dlq_producer: KafkaJsonProducer,
        writer: SpiceDBWriter | None = None,
        subject_normalization_type: str | None = None,
    ) -> None:
        """Initializes the flusher.

        Args:
            spicedb_cfg: SpiceDB connector configurations.
            kafka_cfg: Kafka connector configurations.
            dlq_producer: Kafka producer targeting the dead-letter queue.
            writer: Optional pre-configured SpiceDBWriter instance.
            subject_normalization_type: Optional fallback type for unstructured subjects.
        """
        self._spicedb_cfg = spicedb_cfg
        self._kafka_cfg = kafka_cfg
        self._dlq_producer = dlq_producer
        self._subject_normalization_type = subject_normalization_type

        self._writer = writer or SpiceDBWriter(
            spicedb_cfg, subject_normalization_type=subject_normalization_type
        )
        self._dlq_topic = resolve_authz_dlq_topic(kafka_cfg)

    async def run_forever(
        self,
        *,
        conn: AsyncConnection[TupleRow],
        poll_interval_s: float = 0.5,
        batch_size: int = 50,
        stop_event: asyncio.Event | None = None,
    ) -> None:
        """Runs the continuous ingestion worker loop.

        Args:
            conn: Postgres database connection context.
            poll_interval_s: Secondary delay time when no rows are available.
            batch_size: Maximum records processed in a single cycle.
            stop_event: Optional trigger to cleanly exit the loop.
        """
        while stop_event is None or not stop_event.is_set():
            try:
                rows = await self._claim_due_rows(conn=conn, limit=batch_size)
                if not rows:
                    await asyncio.sleep(poll_interval_s)
                    continue

                for row in rows:
                    if _utcnow() < row.lease_until:
                        await self._flush_one(conn=conn, row=row)

            except Exception as error:
                if isinstance(error, OperationalError) and conn.closed:
                    raise
                logger.error("authz_outbox_loop_failed", outcome="unavailable")
                await asyncio.sleep(1.0)

    async def _claim_due_rows(
        self, *, conn: AsyncConnection[TupleRow], limit: int
    ) -> list[OutboxRow]:
        """Claim a batch and retain each PostgreSQL row version for completion.

        A new claim or producer update creates a new version. The completion
        predicate uses xmin only within a live lease to avoid relying on
        transaction ID uniqueness across wraparound.
        """
        now = _utcnow()
        lease_until = now + timedelta(seconds=_OUTBOX_LEASE_SECONDS)

        async with conn.transaction():
            res = await conn.execute(
                """
                WITH due AS (
                    SELECT id
                    FROM authz_outbox
                    WHERE next_retry_at <= %s
                    ORDER BY next_retry_at ASC
                    FOR UPDATE SKIP LOCKED
                    LIMIT %s
                )
                UPDATE authz_outbox AS outbox
                SET next_retry_at = %s,
                    updated_at = NOW()
                FROM due
                WHERE outbox.id = due.id
                RETURNING outbox.id, outbox.tenant_id, outbox.object_id,
                          outbox.tuples_json, outbox.attempts, outbox.xmin::text
                """,
                (now, int(limit), lease_until),
            )
            claimed_rows = await res.fetchall()

        out: list[OutboxRow] = []

        for claim in claimed_rows:
            row_id, raw_tenant, object_id, tuples_json, attempts, version = (
                _CLAIM_ROW.validate_python(claim, strict=True)
            )
            try:
                tenant_id = normalize_tenant_id(raw_tenant)
                tuples = self._parse_tuples(
                    tuples_json=tuples_json,
                    tenant_id=tenant_id,
                )
                out.append(
                    OutboxRow(
                        id=row_id,
                        tenant_id=tenant_id,
                        object_id=object_id,
                        tuples=tuples,
                        attempts=attempts,
                        version=version,
                        lease_until=lease_until,
                    )
                )
            except Exception:
                await self._dlq_poison_pill(
                    conn=conn,
                    row_id=row_id,
                    tenant_id=raw_tenant,
                    object_id=object_id,
                    tuples_json=tuples_json,
                    version=version,
                    reason="tuple_parse_failed",
                )

        return out

    def _split_reference(self, value: str, field_name: str) -> tuple[str, str]:
        """Splits an identity reference string into its type and identifier components."""
        if ":" not in value:
            if field_name == "subject" and self._subject_normalization_type:
                logger.warning(
                    "applying_subject_normalization_fallback",
                    original_value=value,
                    fallback_type=self._subject_normalization_type,
                )
                return self._subject_normalization_type, value
            raise TenantIsolationError(f"{field_name} reference is malformed")

        ref_type, ref_id = value.split(":", 1)
        if not ref_type or not ref_id:
            raise TenantIsolationError(f"{field_name} reference is incomplete")
        return ref_type, ref_id

    def _scope_resource(self, tenant_id: str, resource: str) -> str:
        """Ensures the resource token contains a valid prefix for cross-tenant isolation."""
        resource_type, resource_id = self._split_reference(resource, "resource")
        if resource_id == tenant_id or resource_id.startswith(f"{tenant_id}/"):
            return resource
        raise TenantIsolationError(
            f"{resource_type} resource is not explicitly tenant scoped",
            tenant_id=tenant_id,
        )

    def _parse_tuples(
        self, *, tuples_json: object, tenant_id: str
    ) -> list[AuthzTuple]:
        """Parses raw JSON bytes or string arrays into a list of AuthzTuple schemas."""
        tenant_id_val = normalize_tenant_id(tenant_id)
        if tuples_json is None:
            raise TenantIsolationError("tuples_json is missing")

        data: object = tuples_json
        if isinstance(tuples_json, memoryview):
            data = cast(object, orjson.loads(tuples_json.tobytes()))
        elif isinstance(tuples_json, (str, bytes, bytearray)):
            data = cast(object, orjson.loads(tuples_json))

        if not isinstance(data, list):
            raise TenantIsolationError("tuples_json must be a list")

        out: list[AuthzTuple] = []
        for item in cast(list[object], data):
            if not isinstance(item, dict):
                raise TenantIsolationError(
                    "authorization tuple must be an object"
                )
            fields = cast(dict[object, object], item)
            resource = fields.get("resource") or fields.get("object")
            relation = fields.get("relation") or fields.get("permission")
            subject = (
                fields.get("subject")
                or fields.get("principal")
                or fields.get("user")
            )
            if (
                isinstance(resource, str)
                and isinstance(relation, str)
                and isinstance(subject, str)
                and resource
                and relation
                and subject
            ):
                subject_reference, separator, subject_relation = (
                    subject.partition("#")
                )
                subject_type, subject_id = self._split_reference(
                    subject_reference, "subject"
                )
                normalized_subject = (
                    f"{subject_type}:{subject_id}{separator}{subject_relation}"
                )

                out.append(
                    AuthzTuple(
                        tenant_id=tenant_id_val,
                        resource=self._scope_resource(tenant_id_val, resource),
                        relation=relation,
                        subject=normalized_subject,
                    )
                )
            else:
                raise TenantIsolationError("authorization tuple is incomplete")
        if not out:
            raise TenantIsolationError("tuples_json contains no valid tuples")
        return out

    async def _flush_one(
        self, *, conn: AsyncConnection[TupleRow], row: OutboxRow
    ) -> None:
        """Pushes a single outbox record to SpiceDB and removes it on success."""
        max_local = int(self._spicedb_cfg.max_local_retries)
        attempt_n = row.attempts + 1

        lease_seconds = (row.lease_until - _utcnow()).total_seconds()
        if lease_seconds <= 0:
            return

        try:
            async with asyncio.timeout(
                min(_SPICEDB_WRITE_SECONDS, lease_seconds)
            ):
                zed_token = await self._writer.write_relationships(
                    row.tenant_id, row.tuples
                )
        except Exception:
            logger.warning(
                "spicedb_write_failed",
                outbox_id=row.id,
                attempt=attempt_n,
                outcome="unavailable",
            )

            if attempt_n >= max_local:
                await self._send_to_dlq_and_reschedule(
                    conn=conn,
                    row=row,
                    attempt_n=attempt_n,
                    error="Authorization materialization unavailable",
                )
                return

            delay_ms = _compute_backoff(
                base_ms=int(self._spicedb_cfg.base_retry_ms),
                max_ms=int(self._spicedb_cfg.max_retry_ms),
                attempt=attempt_n,
            )
            await self._reschedule(
                conn=conn,
                row=row,
                attempt_n=attempt_n,
                delay_ms=delay_ms,
            )
            return

        logger.info(
            "authorization_outbox_materialized",
            tenant_id=row.tenant_id,
            object_id=row.object_id,
            relationship_count=len(row.tuples),
            zed_token=zed_token,
            execution_identity="service:vision-authz-materializer",
        )

        if await self._delete_claim(conn, row.id, row.tenant_id, row.version):
            logger.debug(
                "authz_outbox_flushed",
                outbox_id=row.id,
                object_id=row.object_id,
            )

    @staticmethod
    async def _delete_claim(
        conn: AsyncConnection[TupleRow],
        row_id: int,
        tenant_id: str,
        version: str,
    ) -> bool:
        """Acknowledge only this version while its lease is still live."""
        async with conn.transaction():
            cursor = await conn.execute(
                """
                DELETE FROM authz_outbox
                WHERE id = %s AND tenant_id = %s
                  AND xmin = %s::xid AND next_retry_at > %s
                """,
                (row_id, tenant_id, version, _utcnow()),
            )
            return cursor.rowcount == 1

    async def _reschedule(
        self,
        *,
        conn: AsyncConnection[TupleRow],
        row: OutboxRow,
        attempt_n: int,
        delay_ms: int,
    ) -> None:
        """Reschedule the failed version while leaving newer work pending."""
        now = _utcnow()
        next_retry = now + timedelta(milliseconds=delay_ms)
        async with conn.transaction():
            await conn.execute(
                """
                UPDATE authz_outbox
                SET attempts = %s,
                    next_retry_at = %s,
                    updated_at = NOW()
                WHERE id = %s AND tenant_id = %s
                  AND xmin = %s::xid AND next_retry_at > %s
                """,
                (
                    attempt_n,
                    next_retry,
                    row.id,
                    row.tenant_id,
                    row.version,
                    now,
                ),
            )

    async def _send_to_dlq_and_reschedule(
        self,
        *,
        conn: AsyncConnection[TupleRow],
        row: OutboxRow,
        attempt_n: int,
        error: str,
    ) -> None:
        """Publishes a tracking envelope into Kafka and defers local retries."""
        payload: dict[str, JsonValue] = {
            "kind": "authz_outbox_flush_failed",
            "outbox_id": row.id,
            "tenant_id": row.tenant_id,
            "object_id": row.object_id,
            "attempts": attempt_n,
            "error": error,
            "tuples": [
                {
                    "resource": t.resource,
                    "relation": t.relation,
                    "subject": t.subject,
                }
                for t in row.tuples
            ],
            "ts": _utcnow().isoformat(),
        }
        key = f"{row.tenant_id}:{row.object_id}"

        await self._dlq_producer.produce_json(
            topic=self._dlq_topic, key=key, payload=payload
        )

        await self._reschedule(
            conn=conn,
            row=row,
            attempt_n=attempt_n,
            delay_ms=60_000,
        )

        logger.error(
            "authz_sent_to_dlq",
            outbox_id=row.id,
            dlq_topic=self._dlq_topic,
            tenant_id=row.tenant_id,
            object_id=row.object_id,
        )

    async def _dlq_poison_pill(
        self,
        *,
        conn: AsyncConnection[TupleRow],
        row_id: int,
        tenant_id: str,
        object_id: str,
        tuples_json: object,
        version: str,
        reason: str,
    ) -> None:
        """Ejects unparseable payloads directly to Kafka and deletes them from the outbox."""
        serialized_tuples: JsonValue
        if isinstance(tuples_json, bytes):
            serialized_tuples = {
                "encoding": "base64",
                "data": base64.b64encode(tuples_json).decode("ascii"),
            }
        else:
            serialized_tuples = _JSON_VALUE.validate_python(tuples_json)
        payload: dict[str, JsonValue] = {
            "kind": "authz_outbox_poison_pill",
            "reason": reason,
            "outbox_id": row_id,
            "tenant_id": tenant_id,
            "object_id": object_id,
            "tuples_json": serialized_tuples,
            "ts": _utcnow().isoformat(),
        }
        key = f"{tenant_id}:{object_id}"

        await self._dlq_producer.produce_json(
            topic=self._dlq_topic, key=key, payload=payload
        )

        if await self._delete_claim(conn, row_id, tenant_id, version):
            logger.error(
                "authz_outbox_poison_pill_deleted",
                outbox_id=row_id,
                dlq_topic=self._dlq_topic,
            )
