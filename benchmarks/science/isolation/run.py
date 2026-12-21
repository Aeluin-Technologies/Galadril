"""Supervised concurrent replay and comparisons on a shared installation."""

import asyncio
import math
import secrets
from dataclasses import dataclass
from time import monotonic_ns

from science.isolation.model import (
    Effect,
    Metrics,
    Probe,
    Receipt,
    Scenario,
    Scope,
    TenantPort,
    Trial,
    audit,
)


@dataclass(frozen=True)
class _Sample:
    start: int
    end: int
    receipt: Receipt


def _metrics(samples: tuple[_Sample, ...]) -> Metrics:
    durations = sorted(s.end - s.start for s in samples)
    elapsed = samples[-1].end - samples[0].start
    if durations[0] <= 0:
        raise ValueError("Insufficient clock resolution")

    def percentile(q: int) -> int:
        return durations[(len(samples) * q - 1) // 100]

    return Metrics(
        elapsed_ns=elapsed,
        rows_per_second=sum(s.receipt.rows for s in samples) * 1e9 / elapsed,
        p50_ns=percentile(50),
        p95_ns=percentile(95),
        p99_ns=percentile(99),
        cpu_ns=sum(s.receipt.cpu_ns for s in samples),
        queue_ns=sum(s.receipt.queue_ns for s in samples),
        peak_rss_bytes=max(s.receipt.peak_rss_bytes for s in samples),
    )


@dataclass(frozen=True)
class _Run:
    tenant: str
    samples: tuple[_Sample, ...]
    restart_ns: int | None

    def effect(self, solo: "_Run", origin: int) -> Effect:
        baseline = solo.samples[: len(self.samples)]
        for a, b in zip(baseline, self.samples, strict=True):
            if (
                a.receipt.payload_sha256 != b.receipt.payload_sha256
                or a.receipt.rows != b.receipt.rows
            ):
                raise ValueError("Workload changed between trials")
        reference = _metrics(baseline)
        current = _metrics(self.samples)
        return Effect(
            tenant=self.tenant,
            payloads=tuple(s.receipt.payload_sha256 for s in self.samples),
            baseline=reference,
            current=current,
            throughput_ratio=current.rows_per_second
            / reference.rows_per_second,
            p95_ratio=current.p95_ns / reference.p95_ns,
            restart_ns=self.restart_ns,
            start_offset_ns=self.samples[0].start - origin,
        )


async def _replay(
    port: TenantPort, count: int, delay: float, restart: bool
) -> _Run:
    if delay:
        await asyncio.sleep(delay)
    restart_ns = None
    samples: list[_Sample] = []
    for batch in range(count):
        if restart and batch == 1:
            start = monotonic_ns()
            if await port.interrupt() != batch or await port.resume() != batch:
                raise ValueError("Recovery cursor mismatch")
            restart_ns = monotonic_ns() - start
        start = monotonic_ns()
        receipt = await port.submit(batch)
        samples.append(_Sample(start, monotonic_ns(), receipt))
    return _Run(port.tenant, tuple(samples), restart_ns)


def _overlap(a: _Run, b: _Run) -> int:
    # Exclude restart and idle gaps from overlap. Each lane is sequential.
    i = j = total = 0
    while i < len(a.samples) and j < len(b.samples):
        left, right = a.samples[i], b.samples[j]
        total += max(0, min(left.end, right.end) - max(left.start, right.start))
        if left.end <= right.end:
            i += 1
        else:
            j += 1
    if not total:
        raise ValueError("Concurrent batches did not overlap")
    return total


async def _work(
    scenario: Scenario,
    left: TenantPort,
    right: TenantPort,
    batches: int,
    delay: float,
) -> tuple[_Run, ...]:
    tasks: list[asyncio.Task[_Run]] = []
    async with asyncio.TaskGroup() as group:
        if scenario != Scenario.SOLO_RIGHT:
            tasks.append(
                group.create_task(
                    _replay(
                        left,
                        1 if scenario == Scenario.LIGHT_LEFT else batches,
                        delay if scenario == Scenario.LATE_LEFT else 0,
                        scenario == Scenario.RESTART_LEFT,
                    )
                )
            )
        if scenario != Scenario.SOLO_LEFT:
            tasks.append(
                group.create_task(
                    _replay(
                        right,
                        1 if scenario == Scenario.LIGHT_RIGHT else batches,
                        delay if scenario == Scenario.LATE_RIGHT else 0,
                        scenario == Scenario.RESTART_RIGHT,
                    )
                )
            )
    return tuple(task.result() for task in tasks)


async def _check(port: TenantPort, other: str, probe: Probe) -> None:
    audit(probe, port.tenant, other, await port.inspect(other))


async def _release(port: TenantPort, timeout: float) -> None:
    async with asyncio.timeout(timeout):
        await port.close()


async def _trial(
    scenario: Scenario,
    left: TenantPort,
    right: TenantPort,
    batches: int,
    delay: float,
    timeout: float,
    solo: dict[str, _Run],
) -> Trial:
    run = secrets.token_hex(16)

    def canary() -> Probe:
        return Probe(
            run=run, local_id="science_shared", sentinel=secrets.token_hex(32)
        )

    a, b = canary(), canary()
    try:
        async with asyncio.timeout(timeout):
            async with asyncio.TaskGroup() as setup:
                setup.create_task(left.prepare(a))
                setup.create_task(right.prepare(b))
            origin = monotonic_ns()
            results = await _work(scenario, left, right, batches, delay)
            async with asyncio.TaskGroup() as inspections:
                inspections.create_task(_check(left, right.tenant, a))
                inspections.create_task(_check(right, left.tenant, b))
    finally:
        # Cleanup failure on one lane must not cancel the other's cleanup.
        failures = await asyncio.gather(
            _release(left, timeout),
            _release(right, timeout),
            return_exceptions=True,
        )
        if any(isinstance(reason, BaseException) for reason in failures):
            raise RuntimeError("Tenant fixture cleanup failed")

    if len(results) == 1:
        solo[results[0].tenant] = results[0]
    return Trial(
        run=run,
        scenario=scenario,
        effects=tuple(
            result.effect(solo[result.tenant], origin) for result in results
        ),
        overlap_ns=0 if len(results) == 1 else _overlap(results[0], results[1]),
        checked=tuple(Scope),
    )


async def qualify(
    left: TenantPort,
    right: TenantPort,
    *,
    batches: int = 4,
    stagger_seconds: float = 0.1,
    timeout_seconds: float = 60,
) -> tuple[Trial, ...]:
    """Run isolated and concurrent schedules with two independent principals.

    Each trial and its cleanup have separate deadlines. Any unavailable,
    ambiguous or mixed evidence aborts the qualification.
    """
    if (
        left.tenant == right.tenant
        or not left.tenant
        or not right.tenant
        or not 2 <= batches <= 1024
        or not 0 < stagger_seconds < timeout_seconds
        or not math.isfinite(timeout_seconds)
    ):
        raise ValueError("Invalid tenants or scheduling bounds")
    solo: dict[str, _Run] = {}
    trials: list[Trial] = []
    for scenario in Scenario:
        trials.append(
            await _trial(
                scenario,
                left,
                right,
                batches,
                stagger_seconds,
                timeout_seconds,
                solo,
            )
        )
    return tuple(trials)
