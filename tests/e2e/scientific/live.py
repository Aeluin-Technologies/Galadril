"""Live scientific lane controlled by the approved isolation coordinator."""

import asyncio
import json
import re
from collections.abc import Callable
from enum import StrEnum
from typing import Protocol

from pydantic import SecretStr
from science.isolation import Check, Probe, Receipt
from science.transport import Chunk, Endpoint

from scientific.evidence import Batch, Proof, settle
from scientific.gateway import Controller, Deployment


class Volume(StrEnum):
    """Fixed capture sizes for the same two-tenant schedule."""

    PILOT = "pilot"
    STANDARD = "standard"

    @property
    def rows(self) -> int:
        """Number of original observations in one baseline capture."""
        return 2 if self is Volume.PILOT else 16

    def pair(self, *, asymmetric: bool) -> tuple[int, int]:
        """Double only the machine lane in the contention phase."""
        return (2 * self.rows if asymmetric else self.rows, self.rows)


def worker_profile(pin: Deployment, feed: Endpoint, gateway: str) -> SecretStr:
    """Render a private HTTP sidecar profile for a reviewed TLS authority.

    The operator must independently constrain DNS, networking and the worker
    identity. The worker applies its own canonical hostname admission rules.
    """
    match = re.fullmatch(
        r"https://(?:[a-z0-9-]+\.)+[a-z]{2,63}:([1-9][0-9]{0,4})", gateway
    )
    if match is None or int(match.group(1)) > 65535 or pin.connector != "http":
        raise ValueError(
            "Expected a reviewed HTTPS control origin and HTTP reader"
        )
    profile = feed.profile(pin.connection, pin.selection)
    profile["maxBytes"] = pin.max_bytes
    return SecretStr(
        json.dumps(
            {"worker": pin.worker, "gateway": gateway, "profiles": [profile]}
        )
    )


class Operator(Protocol):
    """Privileged operations bound to a single isolated worker namespace."""

    async def reset(self, probe: Probe) -> None:
        """Establish reserved fixtures and discard previous trial state."""
        ...

    async def expose(self, snapshot: Chunk) -> None:
        """Publish only the immutable snapshot at the worker's approved peer."""
        ...

    async def observe(self, batch: Batch) -> tuple[tuple[Proof, ...], Receipt]:
        """Authenticate all stage records and read attributed resource counters."""
        ...

    async def stop(self) -> int:
        """Stop the worker and return its independently observed durable cursor."""
        ...

    async def start(self) -> int:
        """Reauthenticate the worker and recover its durable cursor."""
        ...

    async def check(self, other: str) -> tuple[Check, ...]:
        """Verify current canary and authenticated peer denial on every surface."""
        ...

    async def release(self) -> None:
        """Stop the peer and remove only this lane's temporary resources."""
        ...


class LiveTenant:
    """One Gateway administration session, controlled worker and audit plane."""

    def __init__(
        self,
        control: Controller,
        operator: Operator,
        snapshot: Callable[[int], Chunk],
    ) -> None:
        self._control = control
        self._operator = operator
        self._snapshot = snapshot
        self._run = ""
        self._next = 0
        self._stopped = False

    @property
    def tenant(self) -> str:
        """Return the immutable authorized tenant."""
        return self._control.deployment.tenant

    async def _chunk(self, index: int) -> Chunk:
        chunk = await asyncio.to_thread(self._snapshot, index)
        if (
            not chunk.envelope
            or len(chunk.payload) > self._control.deployment.max_bytes
        ):
            raise ValueError("Invalid Bronze envelope")
        return chunk

    async def prepare(self, probe: Probe) -> None:
        """Probe a real non-scoring read before enabling submissions."""
        if self._run:
            raise RuntimeError("Lane still in use")
        await self._operator.reset(probe)
        await self._operator.expose(await self._chunk(0))
        await self._control.prepare(probe.run)
        self._run = probe.run
        self._next = 0
        self._stopped = False

    async def submit(self, batch: int) -> Receipt:
        """Keep the upstream bytes fixed until every protected effect settles."""
        if not self._run or self._stopped or self._next != batch:
            raise ValueError("Invalid submission cursor")
        pin = self._control.deployment
        chunk = await self._chunk(batch)
        await self._operator.expose(chunk)
        generation = await self._control.activate()
        try:
            binding = Batch(
                tenant=self.tenant,
                run=self._run,
                pipeline=pin.pipeline,
                revision=pin.revision,
                source=self._control.name,
                generation=generation,
                selection=pin.selection,
                payload_sha256=chunk.sha256,
                rows=len(chunk.rows),
                index=batch,
            )
            proofs, receipt = await self._operator.observe(binding)
            settle(binding, proofs)
            if (receipt.payload_sha256, receipt.rows) != (
                binding.payload_sha256,
                binding.rows,
            ):
                raise ValueError(
                    "Resource receipt differs from the submitted batch"
                )
        finally:
            await self._control.suspend()
        self._next += 1
        return receipt

    async def interrupt(self) -> int:
        """Stop only between confirmed batches."""
        if not self._run or not self._next or self._stopped:
            raise ValueError("No durable submission")
        self._stopped = True
        return await self._operator.stop()

    async def resume(self) -> int:
        """Reject an independently recovered cursor that differs from the ledger."""
        if not self._stopped:
            raise ValueError("Lane still running")
        cursor = await self._operator.start()
        if cursor != self._next:
            raise ValueError("Lost durable submission")
        self._stopped = False
        return cursor

    async def inspect(self, other_tenant: str) -> tuple[Check, ...]:
        """Collect scoped access checks for independent coordinator validation."""
        return await self._operator.check(other_tenant)

    async def close(self) -> None:
        """Release operator resources even if the Gateway refuses retirement."""
        try:
            await self._control.close()
        finally:
            await self._operator.release()
        self._run = ""
