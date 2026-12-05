"""Verify Rust-issued execution ownership in a tenant write transaction."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from uuid import UUID

    from psycopg import AsyncConnection
    from psycopg.rows import TupleRow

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
        ):
            raise ExecutionFenceLost()

        return cls(
            tenant_id=tenant_id,
            publication_revision=publication_revision,
            attempt=attempt,
            _idempotency_key=f"vision/1/{pipeline_identity}/{command_id}/{step}",
            _lease_token=lease_token,
        )

    async def lock(self, connection: AsyncConnection[TupleRow]) -> None:
        """Lock the claim until the caller's tenant transaction ends.

        Raises:
            ExecutionFenceLost: The row is absent, inactive, or scoped elsewhere.
        """
        result = await connection.execute(
            "SELECT public.vision_lock_execution_fence(%s, %s, %s, %s, %s)",
            (
                self._idempotency_key,
                self._lease_token,
                self.tenant_id,
                self.publication_revision,
                self.attempt,
            ),
        )
        if await result.fetchone() != (True,):
            raise ExecutionFenceLost()
