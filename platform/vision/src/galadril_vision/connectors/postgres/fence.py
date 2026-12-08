"""Verify Rust-issued execution ownership in a tenant write transaction."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from hashlib import sha256
from typing import TYPE_CHECKING, LiteralString

from psycopg.types.json import Jsonb

if TYPE_CHECKING:
    from uuid import UUID

    from psycopg import AsyncConnection
    from psycopg.rows import TupleRow
    from pydantic import JsonValue

_EXECUTION_IDENTITY = re.compile(
    r"(?P<tenant>[A-Za-z0-9_-]{1,64})/[A-Za-z0-9_-]{1,128}/"
    r"(?P<revision>[A-Za-z0-9_-]{20,128})"
)


class ExecutionFenceLost(RuntimeError):
    """The Rust claim no longer authorizes a durable effect."""

    def __init__(self) -> None:
        """Report a stale or mismatched claim without exposing its token."""
        super().__init__("The execution lease no longer grants write authority")


@dataclass(frozen=True, slots=True, kw_only=True)
class ExecutionFence:
    """Opaque claim capability bound to one admitted scientific command."""

    tenant_id: str
    publication_revision: str
    attempt: int
    _idempotency_key: str = field(repr=False)
    _lease_token: UUID = field(repr=False)
    _admission_fingerprint: bytes = field(repr=False)

    @classmethod
    def for_command(
        cls,
        *,
        tenant_id: str,
        pipeline_identity: str,
        publication_revision: str,
        step: str,
        command_id: UUID,
        attempt: int,
        lease_token: UUID,
        admission: str,
    ) -> ExecutionFence:
        """Derive the ledger key from the pinned scope and private claim token.

        The worker supplies the token from the private execution protocol.
        The remaining fields identify its validated publication and command.

        Raises:
            ExecutionFenceLost: The execution scope cannot name a Rust claim.
        """
        identity = _EXECUTION_IDENTITY.fullmatch(pipeline_identity)
        if (
            identity is None
            or identity["tenant"] != tenant_id
            or identity["revision"] != publication_revision
            or not (1 <= len(step) <= 255)
            or step.strip() != step
            or "\0" in step
            or not (0 <= attempt <= 2**31 - 1)
            or not admission
            or admission.strip() != admission
            or len(admission) > 4096
        ):
            raise ExecutionFenceLost()

        return cls(
            tenant_id=tenant_id,
            publication_revision=publication_revision,
            attempt=attempt,
            _idempotency_key=f"vision/1/{pipeline_identity}/{command_id}/{step}",
            _lease_token=lease_token,
            _admission_fingerprint=sha256(admission.encode()).digest(),
        )

    async def lock(self, connection: AsyncConnection[TupleRow]) -> None:
        """Lock the claim and stage the effect marker in the same transaction.

        A rollback discards the marker together with graph and outbox writes.

        Raises:
            ExecutionFenceLost: The effect is stale, out of scope, or committed.
        """
        await self._require(
            connection,
            "SELECT public.vision_begin_sink_effect(%s, %s, %s, %s, %s, %s)",
        )

    async def enter_identity_work(
        self, connection: AsyncConnection[TupleRow]
    ) -> None:
        """Acquire tenant-wide ownership on the worker's open transaction.

        Raises:
            ExecutionFenceLost: Another worker owns the state or the claim is stale.
        """
        await self._require(
            connection,
            "SELECT public.vision_enter_identity_work(%s, %s, %s, %s, %s, %s)",
        )

    async def finish_identity_work(
        self, connection: AsyncConnection[TupleRow], output_wire: str
    ) -> None:
        """Stage the exact outcome and fence all preceding prototype writes.

        Raises:
            ExecutionFenceLost: This transaction no longer owns the claim.
        """
        await self._require(
            connection,
            "SELECT public.vision_finish_identity_work(%s, %s, %s, %s, %s, %s, %s)",
            (output_wire,),
        )

    async def _require(
        self,
        connection: AsyncConnection[TupleRow],
        statement: LiteralString,
        arguments: tuple[str, ...] = (),
    ) -> None:
        result = await connection.execute(
            statement,
            (*self._parameters(), *arguments),
        )
        if await result.fetchone() != (True,):
            raise ExecutionFenceLost()

    async def record_result(
        self,
        connection: AsyncConnection[TupleRow],
        result: dict[str, JsonValue],
    ) -> None:
        """Record one causal outcome in the same transaction as its effects.

        Raises:
            ExecutionFenceLost: The caller does not own the active effect marker
                in this transaction, or the result was already recorded.
        """
        receipt = await connection.execute(
            "SELECT public.vision_record_effect_result(%s, %s, %s, %s, %s, %s, %s)",
            (*self._parameters(), Jsonb(result)),
        )
        if await receipt.fetchone() != (True,):
            raise ExecutionFenceLost()

    def _parameters(self) -> tuple[str, UUID, str, str, int, bytes]:
        return (
            self._idempotency_key,
            self._lease_token,
            self.tenant_id,
            self.publication_revision,
            self.attempt,
            self._admission_fingerprint,
        )
