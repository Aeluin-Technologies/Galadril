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
from psycopg import AsyncConnection
from psycopg.rows import TupleRow
from pydantic import JsonValue, TypeAdapter
from structlog.stdlib import get_logger

logger = get_logger(__name__)
_JSON_VALUE: TypeAdapter[JsonValue] = TypeAdapter(JsonValue)

_OUTBOX_LEASE_SECONDS = 30.0


@dataclass(frozen=True, slots=True)
class OutboxRow:
    id: int
    tenant_id: str
    object_id: str
    tuples: list[AuthzTuple]
    attempts: int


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
                    await self._flush_one(conn=conn, row=row)

            except Exception:
                logger.error("authz_outbox_loop_failed", outcome="unavailable")
                await asyncio.sleep(1.0)

    async def _claim_due_rows(
        self, *, conn: AsyncConnection[TupleRow], limit: int
    ) -> list[OutboxRow]:
        """Locks, leases, and fetches the next batch of rows from the outbox table."""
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
                          outbox.tuples_json, outbox.attempts
                """,
                (now, int(limit), lease_until),
            )
            # Match the column order and types in RETURNING.
            raw_rows = cast(
                list[tuple[int, str, str, object, int]], await res.fetchall()
            )

        out: list[OutboxRow] = []

        for row_id, raw_tenant, object_id, tuples_json, attempts in raw_rows:
            try:
                tenant_id = normalize_tenant_id(raw_tenant)
                tuples = self._parse_tuples(
                    tuples_json=tuples_json,
                    tenant_id=tenant_id,
                )
                out_append(
                    OutboxRow(
                        id=row_id,
                        tenant_id=tenant_id,
                        object_id=object_id,
                        tuples=tuples,
                        attempts=attempts,
                    )
                )
            except Exception:
                await self._dlq_poison_pill(
                    conn=conn,
                    row_id=row_id,
                    tenant_id=raw_tenant,
                    object_id=object_id,
                    tuples_json=tuples_json,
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

        try:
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
                row_id=row.id,
                tenant_id=row.tenant_id,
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

        async with conn.transaction():
            await conn.execute(
                "DELETE FROM authz_outbox WHERE id = %s AND tenant_id = %s",
                (row.id, row.tenant_id),
            )

        logger.debug(
            "authz_outbox_flushed", outbox_id=row.id, object_id=row.object_id
        )

    async def _reschedule(
        self,
        *,
        conn: AsyncConnection[TupleRow],
        row_id: int,
        tenant_id: str,
        attempt_n: int,
        delay_ms: int,
    ) -> None:
        """Updates the tracking markers and scheduling timers on a deferred record."""
        next_retry = _utcnow() + timedelta(milliseconds=int(delay_ms))
        tenant_id_val = normalize_tenant_id(tenant_id)
        async with conn.transaction():
            await conn.execute(
                """
                UPDATE authz_outbox
                SET attempts = %s,
                    next_retry_at = %s,
                    updated_at = NOW()
                WHERE id = %s AND tenant_id = %s
                """,
                (int(attempt_n), next_retry, int(row_id), tenant_id_val),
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
            row_id=row.id,
            tenant_id=row.tenant_id,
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

        async with conn.transaction():
            await conn.execute(
                "DELETE FROM authz_outbox WHERE id = %s AND tenant_id = %s",
                (int(row_id), str(tenant_id)),
            )

        logger.error(
            "authz_outbox_poison_pill_deleted",
            outbox_id=row_id,
            dlq_topic=self._dlq_topic,
        )
