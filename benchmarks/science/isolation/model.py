"""Private observations and paired performance measurements."""

import re
from dataclasses import dataclass
from enum import StrEnum, auto
from typing import Protocol


class Scope(StrEnum):
    """Independently observed tenant boundaries."""

    OBSERVATION = auto()
    ONTOLOGY = auto()
    GRAPH = auto()
    MODEL = auto()
    CACHE = auto()
    PERMIT = auto()
    LEASE = auto()
    IDENTITY = auto()
    ANALYTICS = auto()
    STUDIO = auto()


class Scenario(StrEnum):
    """Order fixes the solo baselines before paired comparisons."""

    SOLO_LEFT = auto()
    SOLO_RIGHT = auto()
    TOGETHER = auto()
    LATE_LEFT = auto()
    LATE_RIGHT = auto()
    LIGHT_LEFT = auto()
    LIGHT_RIGHT = auto()
    RESTART_LEFT = auto()
    RESTART_RIGHT = auto()


@dataclass(frozen=True, kw_only=True)
class Probe:
    """A reserved collision fixture outside the scored stream."""

    run: str
    local_id: str
    sentinel: str


@dataclass(frozen=True, kw_only=True)
class Check:
    """Owned canary observations plus an authenticated cross-tenant denial."""

    scope: Scope
    tenant: str
    run: str
    local_id: str
    sentinels: tuple[str, ...]
    foreign_tenant: str
    foreign_denied: bool


def audit(
    probe: Probe, tenant: str, other: str, checks: tuple[Check, ...]
) -> None:
    """Require one unambiguous owner result and peer denial per surface."""
    if tenant == other or len(checks) != len(Scope):
        raise ValueError("Invalid isolation evidence count or subjects")
    remaining = set(Scope)
    for check in checks:
        if (
            check.scope not in remaining
            or check.tenant != tenant
            or check.run != probe.run
            or check.local_id != probe.local_id
            or check.sentinels != (probe.sentinel,)
            or check.foreign_tenant != other
            or check.foreign_denied is not True
        ):
            raise ValueError(f"Isolation evidence rejected for {check.scope}")
        remaining.remove(check.scope)


@dataclass(frozen=True, kw_only=True)
class Receipt:
    """One settled end-to-end batch with tenant-attributed resource counters."""

    payload_sha256: str
    rows: int
    cpu_ns: int
    peak_rss_bytes: int
    queue_ns: int

    def __post_init__(self) -> None:
        if (
            re.fullmatch("[0-9a-f]{64}", self.payload_sha256) is None
            or min(self.rows, self.peak_rss_bytes) <= 0
            or min(self.cpu_ns, self.queue_ns) < 0
        ):
            raise ValueError("Invalid settlement receipt")


class TenantPort(Protocol):
    """One independently authenticated and exclusively assigned deployment."""

    @property
    def tenant(self) -> str:
        """Return the immutable authorized tenant."""
        ...

    async def prepare(self, probe: Probe) -> None:
        """Reset the workload, install the probe and await all local effects."""
        ...

    async def submit(self, batch: int) -> Receipt:
        """Replay the next frozen input and wait for durable settlement."""
        ...

    async def interrupt(self) -> int:
        """Stop the worker and return its committed next-batch offset."""
        ...

    async def resume(self) -> int:
        """Start a fresh authenticated worker and return its recovered cursor."""
        ...

    async def inspect(self, other_tenant: str) -> tuple[Check, ...]:
        """Read the scoped fixture and attempt authenticated peer access."""
        ...

    async def close(self) -> None:
        """Release owned state, including partially prepared fixtures."""
        ...


@dataclass(frozen=True, kw_only=True)
class Metrics:
    """Monotonic client timings and operation-attributed resource usage."""

    elapsed_ns: int
    rows_per_second: float
    p50_ns: int
    p95_ns: int
    p99_ns: int
    cpu_ns: int
    peak_rss_bytes: int
    queue_ns: int


@dataclass(frozen=True, kw_only=True)
class Effect:
    """Compare equal prefixes of a workload to the solo run."""

    tenant: str
    payloads: tuple[str, ...]
    baseline: Metrics
    current: Metrics
    p95_ratio: float
    throughput_ratio: float
    restart_ns: int | None
    start_offset_ns: int


@dataclass(frozen=True, kw_only=True)
class Trial:
    """Returned only after every boundary has been checked for both tenants."""

    run: str
    scenario: Scenario
    effects: tuple[Effect, ...]
    overlap_ns: int
    checked: tuple[Scope, ...]
