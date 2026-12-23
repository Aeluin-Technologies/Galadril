"""Per-phase Docker cgroup deltas for the private scientific fixture.

Vision and managed Ray processes share worker cgroups. No counter in this
report claims tenant or process attribution. Memory is sampled usage, not RSS.
Missing or discontinuous windows invalidate cumulative deltas.
"""

import asyncio
import json
import os
import re
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from time import monotonic_ns
from typing import Protocol

import httpx
from pydantic import BaseModel, ConfigDict, Field, NonNegativeInt, PositiveInt

_PHASES = frozenset(
    {
        "solo_left",
        "solo_right",
        "concurrent",
        "staggered",
        "asymmetric",
        "restart",
        "recovery",
    }
)
_SERVICES = (
    "intake",
    "vision-cpu-ingress",
    "vision-cpu-worker",
    "vision-cpu-command-worker",
    "vision-cpu-causal-worker",
)
_ROLES = (*_SERVICES, "acquisition_left", "acquisition_right")


class Environment(Protocol):
    """Resolve the running Compose deployment without exposing its configuration."""

    async def cpu_vision_container_ids(
        self, services: tuple[str, ...]
    ) -> tuple[str, ...]: ...


class Workers(Protocol):
    """Resolve the two acquisition JVMs in frozen left/right order."""

    def container_ids(self) -> tuple[str, ...]: ...


class _Stats(BaseModel):
    model_config = ConfigDict(
        strict=True, hide_input_in_errors=True, frozen=True
    )


class _State(_Stats):
    running: bool = Field(alias="Running")
    oom: bool = Field(alias="OOMKilled")
    code: int = Field(alias="ExitCode", ge=0, le=255)


class _Inspection(_Stats):
    identity: str = Field(alias="Id")
    state: _State = Field(alias="State")


async def _disposition(client: httpx.AsyncClient, container: str) -> str:
    """Inspect only on failure. Exit 137 alone cannot establish an OOM kill."""
    try:
        async with asyncio.timeout(4):
            response = await client.get(f"/containers/{container}/json")
            response.raise_for_status()
            item = _Inspection.model_validate_json(response.content)
            if not item.identity.startswith(container):
                return "unavailable"
            if item.state.running:
                return "running"
            return "oom_killed" if item.state.oom else f"exit_{item.state.code}"
    except (TimeoutError, httpx.HTTPError, ValueError):
        return "unavailable"


async def _causal_exit(client: httpx.AsyncClient, container: str) -> str:
    """Match only known terminal Rust errors. Never forward Docker log text."""
    try:
        async with asyncio.timeout(4):
            response = await client.get(
                f"/containers/{container}/logs?stderr=true&tail=8"
            )
            response.raise_for_status()
            last = response.content.rstrip().rsplit(b"\n", 1)[-1]
            if (
                last.startswith(b"\x02\0\0\0")
                and int.from_bytes(last[4:8], "big") == len(last) - 7
            ):
                last = last[8:]
            return {
                b"Error: Authorization(Denied)": "authorization_denied",
                b"Error: Authorization(Unavailable)": "authorization_unavailable",
                b"Error: Ledger(LeaseLost)": "lease_lost",
                b"Error: Ledger(Storage)": "ledger_storage",
                b"Error: CausalCommitUnconfirmed": "causal_commit_unconfirmed",
                b"Error: CessationUnconfirmed": "cessation_unconfirmed",
                b"Error: Publish(Authorization(Denied))": "release_denied",
                b"Error: Publish(Completion(Denied))": "completion_denied",
                b"Error: InProgress": "in_progress",
            }.get(last, "unknown")
    except (TimeoutError, httpx.HTTPError):
        return "unavailable"


class _Usage(_Stats):
    total_usage: NonNegativeInt


class _Throttle(_Stats):
    throttled_time: NonNegativeInt | None = None
    periods: NonNegativeInt | None = None
    throttled_periods: NonNegativeInt | None = None


class _Cpu(_Stats):
    cpu_usage: _Usage
    throttling_data: _Throttle | None = None


class _Memory(_Stats):
    usage: NonNegativeInt
    limit: PositiveInt | None = None


class _Tasks(_Stats):
    current: NonNegativeInt | None = None


class _Frame(_Stats):
    id: str | None = None
    cpu_stats: _Cpu
    memory_stats: _Memory
    pids_stats: _Tasks | None = None


@dataclass
class _Counter:
    previous: int | None = None
    increase: int | None = None

    def append(self, value: int | None) -> bool:
        previous = self.previous
        self.previous = value
        if value is None or previous is None:
            return False
        if value < previous:
            return True
        self.increase = (self.increase or 0) + value - previous
        return False


class _Window:
    def __init__(self) -> None:
        self.samples = 0
        self.missed = 0
        self.resets = 0
        self._cpu = _Counter()
        self._throttle = _Counter()
        self._periods = _Counter()
        self._limited = _Counter()
        self._peak: int | None = None
        self._tasks: int | None = None
        self._pressure: float | None = None
        self._missing_throttle = False

    def append(self, frame: _Frame | None) -> None:
        if frame is None:
            self.missed += 1
            return
        self.samples += 1
        throttling = frame.cpu_stats.throttling_data or _Throttle()
        values = (
            throttling.throttled_time,
            throttling.periods,
            throttling.throttled_periods,
        )
        self._missing_throttle |= None in values
        resets = (
            self._cpu.append(frame.cpu_stats.cpu_usage.total_usage),
            self._throttle.append(throttling.throttled_time),
            self._periods.append(throttling.periods),
            self._limited.append(throttling.throttled_periods),
        )
        self.resets += int(any(resets))
        memory = frame.memory_stats
        self._peak = max(self._peak or 0, memory.usage)
        if memory.limit is not None:
            self._pressure = max(
                self._pressure or 0.0, memory.usage / memory.limit
            )
        if frame.pids_stats and frame.pids_stats.current is not None:
            self._tasks = max(self._tasks or 0, frame.pids_stats.current)

    def report(self, interrupted: bool) -> dict[str, int | float | None]:
        # Docker can reuse a container ID after restart. A new counter may
        # already exceed the last reading before the worker stopped.
        complete = (
            self.samples >= 2
            and not self.missed
            and not self.resets
            and not interrupted
        )
        valid = complete and not self._missing_throttle
        return {
            "interruption_scheduled": interrupted,
            "samples": self.samples,
            "missed": self.missed,
            "resets": self.resets,
            "cpu_ns": self._cpu.increase if complete else None,
            "throttled_ns": self._throttle.increase if valid else None,
            "periods": self._periods.increase if valid else None,
            "throttled_periods": self._limited.increase if valid else None,
            "peak_memory_bytes": self._peak,
            "peak_limit_fraction": self._pressure,
            "peak_tasks": self._tasks,
        }


async def _stats(client: httpx.AsyncClient, container: str) -> _Frame | None:
    try:
        async with asyncio.timeout(4):
            response = await client.get(
                f"/containers/{container}/stats?stream=false&one-shot=true"
            )
            response.raise_for_status()
            frame = _Frame.model_validate_json(response.content)
            if frame.id is not None and not frame.id.startswith(container):
                return None
            return frame
    except (TimeoutError, httpx.HTTPError, ValueError):
        return None


async def _containers(
    environment: Environment, workers: Workers
) -> tuple[str, ...]:
    ids = await environment.cpu_vision_container_ids(_SERVICES)
    agents = workers.container_ids()
    containers = ids + agents
    if (
        len(ids) != len(_SERVICES)
        or len(agents) != 2
        or any(not re.fullmatch("[0-9a-f]{12,64}", item) for item in containers)
    ):
        raise ValueError("Invalid fixture containers")
    ordered = sorted(containers)
    if any(b.startswith(a) for a, b in zip(ordered, ordered[1:], strict=False)):
        raise ValueError("Ambiguous fixture containers")
    return containers


@asynccontextmanager
async def collect(
    client: httpx.AsyncClient,
    environment: Environment,
    workers: Workers,
    phase: str,
) -> AsyncGenerator[dict[str, object]]:
    """Bracket each phase with two parallel snapshots and sample every second."""
    if phase not in _PHASES:
        raise ValueError("Invalid scientific phase")
    containers = await _containers(environment, workers)
    windows = tuple(_Window() for _ in containers)
    stopped = asyncio.Event()

    async def observe() -> None:
        frames = await asyncio.gather(
            *(_stats(client, slot) for slot in containers)
        )
        for window, frame in zip(windows, frames, strict=True):
            window.append(frame)

    async def periodic() -> None:
        while not stopped.is_set():
            try:
                await asyncio.wait_for(stopped.wait(), timeout=1)
            except TimeoutError:
                await observe()

    mode = os.getenv("GALADRIL_E2E_VISION_CPU_MODE", "rust-local")
    report: dict[str, object] = {
        "phase": phase,
        "runtime": mode
        if mode in {"rust-local", "rust-ray-managed"}
        else "unknown",
        "completed": False,
    }
    start = monotonic_ns()
    await observe()
    sampler = asyncio.create_task(periodic())
    try:
        yield report
        report["completed"] = True
    finally:
        stopped.set()
        await sampler
        await observe()
        report["window_ns"] = monotonic_ns() - start
        if not report["completed"]:
            states = await asyncio.gather(
                *(_disposition(client, slot) for slot in containers)
            )
            dispositions = dict(zip(_ROLES, states, strict=True))
            report["dispositions"] = dispositions
            causal = "vision-cpu-causal-worker"
            if dispositions[causal] == "exit_1":
                report["causal_exit"] = await _causal_exit(
                    client, containers[_ROLES.index(causal)]
                )
        report["roles"] = {
            name: window.report(
                phase == "restart" and name == "acquisition_left"
            )
            for name, window in zip(_ROLES, windows, strict=True)
        }


@asynccontextmanager
async def monitor(
    environment: Environment, workers: Workers, phase: str
) -> AsyncGenerator[None]:
    """Print a fixed-schema aggregate even when the measured phase fails."""
    async with httpx.AsyncClient(
        transport=httpx.AsyncHTTPTransport(uds="/var/run/docker.sock"),
        base_url="http://docker",
        timeout=3.0,
        trust_env=False,
    ) as client:
        report: dict[str, object] = {}
        try:
            async with collect(client, environment, workers, phase) as report:
                yield
        finally:
            if "roles" in report:
                print(
                    "SCIENCE_RESOURCES",
                    json.dumps(report, sort_keys=True),
                    flush=True,
                )
