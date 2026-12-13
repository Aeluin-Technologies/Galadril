"""Controller claims and transport permissions used by the real ESKG tests."""

from collections.abc import AsyncGenerator, Sequence
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from hashlib import sha256
from typing import Never
from uuid import UUID, uuid4

from galadril_ontology import (
    AuthorizedSymbol,
    GolEffect,
    GolLease,
    GolRequest,
    GolSymbolKind,
)
from galadril_vision.connectors.postgres.client import PostgresClient
from galadril_vision.connectors.postgres.fence import ExecutionFence


class SinkPermitGateway:
    """Supply scoped permits while all PostgreSQL and AGE operations run normally."""

    async def open(self, request: GolRequest, admission: str) -> GolLease:
        assert admission == "sink-admission"
        return GolLease(
            tenantId=request.tenant_id,
            ontologyId="operations",
            ontologyVersion="1.0.0",
            sourceRevision="a" * 32,
            generationId="c" * 32,
            contextId="sink-context",
            symbols=tuple(
                AuthorizedSymbol(
                    key=f"operations::{name}",
                    name=name,
                    kind=kind,
                    version="1.0.0",
                )
                for name, kind in (
                    ("Person", GolSymbolKind.ENTITY),
                    ("Observation", GolSymbolKind.ENTITY),
                    ("Observed", GolSymbolKind.RELATION),
                    ("State", GolSymbolKind.FIELD),
                    ("Embedding", GolSymbolKind.FIELD),
                )
            ),
        )

    @asynccontextmanager
    async def protected(
        self,
        request: GolRequest,
        selected: GolLease,
        admission: str,
        *,
        effects: Sequence[GolEffect],
    ) -> AsyncGenerator[tuple[str | None, ...]]:
        assert request.tenant_id == selected.tenant_id == "tenant-a"
        assert admission == "sink-admission"
        assert len(effects) == 5
        yield tuple(f"sink-receipt-{index}" for index in range(len(effects)))

    async def resume(self, *_args: object, **_kwargs: object) -> Never:
        raise AssertionError("Unexpected lineage resumption")

    def authorized_reads(
        self,
        request: GolRequest,
        selected: GolLease,
        admission: str,
        *,
        effects: Sequence[GolEffect],
    ) -> AbstractAsyncContextManager[tuple[bool, ...]]:
        raise AssertionError("Unexpected state read")


async def claim_sink(
    client: PostgresClient,
    *,
    tenant_id: str,
    pipeline: str,
    revision: str,
    admission: str,
    command_id: UUID,
) -> ExecutionFence:
    """Create the same leased controller claim verified by the production sink."""
    token = uuid4()
    key = f"vision/1/{pipeline}/{command_id}/sink"
    async with client.tenant_connection(tenant_id) as conn:
        await conn.execute(
            """
            INSERT INTO pipeline_executions (
                idempotency_key, tenant_id, pipeline, command_id, correlation_id,
                step, status, attempt, publication_revision, lease_expires_at,
                lease_token, sink_admission_sha256
            ) VALUES (%s, %s, %s, %s, %s, 'sink', 'running', 0, %s,
                      clock_timestamp() + INTERVAL '1 minute', %s, %s)
            """,
            (
                key,
                tenant_id,
                pipeline,
                str(command_id),
                str(command_id),
                revision,
                token,
                sha256(admission.encode()).digest(),
            ),
        )
    return ExecutionFence.for_command(
        tenant_id=tenant_id,
        pipeline_identity=pipeline,
        publication_revision=revision,
        step="sink",
        command_id=command_id,
        attempt=0,
        lease_token=token,
        admission=admission,
    )
