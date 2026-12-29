"""Exact wire bindings for a private live Gateway checkpoint probe."""

from dataclasses import dataclass, field
from hashlib import sha256
from uuid import UUID


@dataclass(frozen=True, slots=True)
class LedgerRow:
    """One completed execution with its original UTF-8 bytes and checkpoint."""

    tenant: str
    pipeline: str
    revision: str
    step: str
    command: UUID
    wire: str = field(repr=False)
    checkpoint: str = field(repr=False)


@dataclass(frozen=True, slots=True)
class Handoff:
    """Original Gateway handoff kept only in the isolated test process."""

    tenant: str
    pipeline: str
    revision: str
    step: str
    source: str = field(repr=False)
    target: str
    command: UUID
    proof: str = field(repr=False)

    def resource(self) -> dict[str, str]:
        """Return the same scoped resource for restore and transfer."""
        return {
            "tenantId": self.tenant,
            "pipelineId": self.pipeline,
            "pipelineRevisionId": self.revision,
            "blockId": self.step,
            "sourceObjectId": self.source,
        }

    def restore(self, row: LedgerRow) -> dict[str, object]:
        """Construct a request for independent verification by Gateway.

        Raises:
            ValueError: If the ledger scope, command or wire bounds differ.
        """
        if (
            row.tenant != self.tenant
            or row.pipeline != self.pipeline
            or row.revision != self.revision
            or row.step != self.step
            or row.command != self.command
            or not 1 <= len(row.wire.encode()) <= 1_048_576
            or not 1 <= len(row.checkpoint.encode()) <= 65_536
            or not self.proof
        ):
            raise ValueError("Invalid study checkpoint binding")
        return {
            **self.resource(),
            "checkpointAction": "restore",
            "commandId": str(self.command),
            "checkpoint": row.checkpoint,
            "commandProofHash": list(sha256(self.proof.encode()).digest()),
            "resultHash": list(sha256(row.wire.encode()).digest()),
            "transferTarget": self.target,
        }
