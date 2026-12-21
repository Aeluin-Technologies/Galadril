"""Opt-in two-tenant qualification with frozen scientific projections."""

import asyncio
import csv
import io
import json
import os
import sys
from contextlib import AsyncExitStack
from dataclasses import dataclass, field
from hashlib import sha256
from time import monotonic_ns
from uuid import UUID, uuid4

import pytest
from assertions import eventually
from authentication import authenticated_token, token_claims
from clients import UPLOADER_ID
from environment import run_command, runfile
from gateway_scenario import GatewayScenario, gateway_scenario
from science.contracts import Observation, csv_bytes
from science.models import OperationalWindow
from science.transport import Chunk
from scientific.acquire import Workers, deployment
from scientific.gateway import Controller
from scientific.live import Volume
from scientific.outcomes import (
    Outcome,
    SinkFailure,
    check_isolation,
    collect_outcome,
    resolve_probe,
)
from scientific.provision import Lane, provision, verify_pins
from scientific.resources import monitor
from scientific.scope import check_scope, prototype_revision
from scientific.studio import verify_studio


@pytest.fixture
def anyio_backend() -> str:
    """Use the same async runtime as the Gateway fixture."""
    return "asyncio"


def _snapshots() -> tuple[tuple[Observation, ...], tuple[Observation, ...]]:
    machine = runfile("tests/e2e/scientific_inputs/machine.csv").read_bytes()
    river = runfile("tests/e2e/scientific_inputs/river.csv").read_bytes()
    return (
        _validate(
            machine,
            "b1df3806d72ce4ff9fa36da8f9cde865e78f6b0f85357005a0b2f67b73804523",
        ),
        _validate(
            river,
            "119d7fa51c65f7c15ff9f2d169e24f3b1c55e3b78b7e6b89afd8a19db4613c1d",
        ),
    )


def _validate(payload: bytes, digest: str) -> tuple[Observation, ...]:
    if sha256(payload).hexdigest() != digest:
        raise ValueError("Unreviewed scientific projection")
    stream = csv.reader(io.StringIO(payload.decode(), newline=""))
    _, _, *channels = next(stream)
    rows = tuple(
        Observation(
            int(index), coordinate, tuple(zip(channels, values, strict=True))
        )
        for index, coordinate, *values in stream
    )
    if len(rows) != 256 or rows[0].index != 0 or csv_bytes(rows) != payload:
        raise ValueError("Invalid source coordinates")
    return rows


async def _session(user: str, tenant: str) -> str:
    return authenticated_token(user, tenant_id=tenant)


@dataclass(frozen=True)
class _Capture:
    lane: Lane
    cleanup: AsyncExitStack
    controllers: list[Controller] = field(default_factory=list, init=False)
    sink_failures: list[SinkFailure] = field(default_factory=list, init=False)
    rows: tuple[Observation, ...]
    side: str

    @property
    def controller(self) -> Controller:
        return self.controllers[-1]

    async def prepare(
        self,
        scenario: GatewayScenario,
        workers: Workers,
        run: str,
        offset: int,
        count: int,
    ) -> Chunk:
        """One generation per snapshot keeps previous deliveries authorized."""
        chunk = Chunk(self.rows[offset : offset + count], envelope=True)
        if len(chunk.rows) != count:
            raise ValueError("Truncated capture")
        await workers.expose(self.lane.tenant, chunk)
        pin = deployment(self.lane.tenant, UPLOADER_ID, self.lane.revision)
        control = Controller(pin, scenario.gateway, _session, token_claims)
        self.cleanup.push_async_callback(control.retire)
        await control.prepare(run)
        self.controllers.append(control)
        return chunk

    async def check(self, workers: Workers) -> None:
        identifier = workers.container_id(self.lane.tenant)
        state = await run_command(
            ("docker", "inspect", "-f", "{{.State.Status}}", identifier)
        )
        if state.strip() != "running":
            raise AssertionError("Acquisition worker terminated")
        await self.controller.require_active()

    async def probe(
        self,
        scenario: GatewayScenario,
        workers: Workers,
        mode: str,
        chunk: Chunk,
        expected_revision: UUID | None,
    ) -> tuple[str, UUID | None]:
        """Observe the current command without retrying a denied effect."""
        before = await prototype_revision(self.lane.tenant)
        if before != expected_revision:
            raise AssertionError(
                "Unexpected prototype revision before activation"
            )
        generation = await self.controller.activate()
        downstream: SinkFailure | None = None
        try:
            decision = await resolve_probe(
                self.lane,
                chunk,
                source=self.controller.name,
                generation=generation,
                expect_creation=before is None,
                check=lambda: self.check(workers),
                denial=scenario.environment.resolution_denial,
            )
        except SinkFailure as terminal:
            # The command and outbox have settled. Finish the other observations
            # before failing the comparison. Never retry a rejected write.
            decision = "resolved"
            downstream = terminal
            failure = terminal.diagnostic
            if failure is not None:

                async def evidence() -> str | None:
                    return await scenario.environment.trial_denial(failure)

                try:
                    detail = await eventually(
                        evidence,
                        timeout_seconds=12.0,
                        description="sink decision",
                    )
                except AssertionError:
                    detail = "unattributed"
                terminal.add_note(f"{mode} {self.side} sink {detail}")
            self.sink_failures.append(terminal)
        after = await prototype_revision(self.lane.tenant)
        if decision == "resolved":
            if after is None or (before is not None and before != after):
                raise AssertionError(
                    "Missing or replaced identity prototype on replay"
                )
        elif before != after:
            raise AssertionError(
                "Denied resolution changed the identity catalogue"
            )
        print(
            "SCIENCE_RESOLVE",
            json.dumps(
                dict(
                    engine=mode,
                    side=self.side,
                    sha256=chunk.sha256,
                    generation=generation,
                    decision=decision,
                    sink="failed"
                    if downstream is not None
                    else "settled"
                    if decision == "resolved"
                    else "not_reached",
                    prototype="unchanged" if before == after else "created",
                ),
                sort_keys=True,
            ),
            flush=True,
        )
        await check_scope(self.lane.tenant, self.controller.name, generation)
        return decision, after

    async def submit(
        self,
        scenario: GatewayScenario,
        workers: Workers,
        phase: str,
        chunk: Chunk,
    ) -> Outcome:
        offset = chunk.rows[0].index
        count = len(chunk.rows)
        if phase == "staggered" and self.side == "right":
            await asyncio.sleep(2)
        start = monotonic_ns()
        generation = await self.controller.activate()
        published = 0

        def record_publication() -> None:
            nonlocal published
            published = monotonic_ns()

        result = await collect_outcome(
            scenario.gateway,
            self.lane,
            chunk,
            scenario.environment.worker_request,
            source=self.controller.name,
            generation=generation,
            published=record_publication,
            check=lambda: self.check(workers),
            denial=scenario.environment.trial_denial,
        )
        print(
            "SCIENCE_CAPTURE",
            json.dumps(
                dict(
                    phase=phase,
                    side=self.side,
                    generation=generation,
                    offset=offset,
                    rows=count,
                    sha256=chunk.sha256,
                    bytes=len(chunk.payload),
                    identities=result.identities,
                    window_observations=result.observations,
                    links=result.causal_links,
                    within_quarter_hour=result.within_quarter_hour,
                    bronze_ns=published - start,
                    total_ns=monotonic_ns() - start,
                ),
                sort_keys=True,
            ),
            flush=True,
        )
        return result


async def _pair(
    scenario: GatewayScenario,
    workers: Workers,
    left: _Capture,
    right: _Capture,
    offset: int,
    count: int,
    right_count: int,
) -> tuple[Chunk, Chunk]:
    run = uuid4().hex
    async with asyncio.TaskGroup() as group:
        left_job = group.create_task(
            left.prepare(scenario, workers, run, offset, count)
        )
        right_job = group.create_task(
            right.prepare(scenario, workers, run, offset, right_count)
        )
    a, b = left_job.result(), right_job.result()
    if left.controller.name != right.controller.name or a.rows[0] == b.rows[0]:
        raise ValueError("Missing collision or sentinel distinction")
    return a, b


async def _compare(
    scenario: GatewayScenario,
    workers: Workers,
    left: _Capture,
    right: _Capture,
    *,
    denial: bool,
) -> None:
    """Hold the authority, publications and ingress fixed for both engines."""
    pins = {
        capture.lane.tenant: capture.lane.revision for capture in (left, right)
    }
    expected: tuple[str, str] | None = None
    decisions: list[str] = []
    catalogue: list[UUID | None] = [None, None]
    for mode in ("local", "ray"):
        if mode == "ray":
            await asyncio.sleep(31)
            await scenario.environment.switch_scientific_to_ray(pins)
        await verify_pins(scenario.gateway, left.lane, right.lane)
        a, b = await _pair(scenario, workers, left, right, 42, 1, 1)
        if expected is not None and (a.sha256, b.sha256) != expected:
            raise AssertionError(
                "Different scientific observations between workers"
            )
        expected = a.sha256, b.sha256
        await asyncio.sleep(31)
        async with asyncio.TaskGroup() as group:
            jobs = [
                group.create_task(
                    capture.probe(scenario, workers, mode, chunk, revision)
                )
                for capture, chunk, revision in zip(
                    (left, right), (a, b), catalogue, strict=True
                )
            ]
        catalogue = []
        for job in jobs:
            decision, revision = job.result()
            decisions.append(decision)
            catalogue.append(revision)
    await verify_pins(scenario.gateway, left.lane, right.lane)
    if failures := left.sink_failures + right.sink_failures:
        raise ExceptionGroup("Downstream failures after resolution", failures)
    expected_result = (
        "gateway write_invariant Flow WriteDown symbol identity_state fresh same_generation"
        if denial
        else "resolved"
    )
    if decisions != [expected_result] * 4:
        raise AssertionError(
            "Unexpected scientific decisions: " + repr(decisions)
        )


async def _challenge(
    scenario: GatewayScenario,
    workers: Workers,
    left: _Capture,
    right: _Capture,
    volume: Volume,
) -> None:
    a, b = await _pair(
        scenario, workers, left, right, 42, *volume.pair(asymmetric=False)
    )
    # The operator's shared connection budget applies to probes and captures.
    await asyncio.sleep(31)
    async with monitor(scenario.environment, workers, "solo_left"):
        first = await left.submit(scenario, workers, "solo_left", a)
    async with monitor(scenario.environment, workers, "solo_right"):
        second = await right.submit(scenario, workers, "solo_right", b)
    for own, peer in ((first, second), (second, first)):
        await check_isolation(scenario.gateway, own, peer)

    for phase, offset in (
        ("concurrent", 74),
        ("staggered", 93),
        ("asymmetric", 114),
        ("recovery", 182),
    ):
        await asyncio.sleep(31)
        if phase == "recovery":
            solo = await right.prepare(
                scenario, workers, uuid4().hex, 150, volume.rows
            )
            await asyncio.sleep(31)
            async with monitor(scenario.environment, workers, "restart"):
                await workers.stop(left.lane.tenant)
                try:
                    uninterrupted = await right.submit(
                        scenario, workers, "restart", solo
                    )
                    await check_isolation(
                        scenario.gateway, uninterrupted, first
                    )
                finally:
                    await workers.start(left.lane.tenant)
            await asyncio.sleep(31)
        a, b = await _pair(
            scenario,
            workers,
            left,
            right,
            offset,
            *volume.pair(asymmetric=phase == "asymmetric"),
        )
        await asyncio.sleep(31)
        async with monitor(scenario.environment, workers, phase):
            async with asyncio.TaskGroup() as group:
                left_job = group.create_task(
                    left.submit(scenario, workers, phase, a)
                )
                right_job = group.create_task(
                    right.submit(scenario, workers, phase, b)
                )
        first, second = left_job.result(), right_job.result()
        for own, peer in ((first, second), (second, first)):
            await check_isolation(scenario.gateway, own, peer)
    for capture, outcome, peer in ((left, first, right), (right, second, left)):
        control = capture.controller
        await check_scope(capture.lane.tenant, control.name, control.generation)
        await verify_studio(
            scenario.gateway,
            control.deployment,
            control.name,
            outcome,
            peer.lane.ontology,
        )
        await control.refresh_active()


@pytest.mark.anyio
async def test_scientific() -> None:
    """Verify fresh deployments, shared names, load, restart and Studio."""
    projections = await asyncio.to_thread(_snapshots)
    workers = Workers(run_command)
    async with (
        gateway_scenario(
            tenant_aliases=("isolated_e2e_tenant",),
            scientific_seed=workers.seed,
        ) as scenario,
        AsyncExitStack() as cleanup,
    ):
        cleanup.push_async_callback(workers.close)
        window = OperationalWindow(os.environ["GALADRIL_E2E_SCIENTIFIC_WINDOW"])
        lanes = await provision(scenario, window)
        (proxy,) = await scenario.environment.cpu_vision_container_ids(
            ("api-proxy",)
        )
        await workers.launch(proxy)
        left = _Capture(lanes[0], cleanup, projections[0], "left")
        right = _Capture(lanes[1], cleanup, projections[1], "right")
        mode = os.environ["GALADRIL_E2E_SCIENTIFIC_SCENARIO"]
        if mode == "single":
            chunk = await left.prepare(scenario, workers, uuid4().hex, 42, 1)
            await asyncio.sleep(31)
            decision, _ = await left.probe(
                scenario, workers, "local", chunk, None
            )
            if left.sink_failures:
                raise ExceptionGroup(
                    "Downstream failure after resolution", left.sink_failures
                )
            if decision != "resolved":
                raise AssertionError(f"Scientific resolve refused: {decision}")
        elif mode in ("compare", "denial"):
            await _compare(
                scenario, workers, left, right, denial=mode == "denial"
            )
        elif mode in ("local", "ray"):
            volume = Volume(os.environ["GALADRIL_E2E_SCIENTIFIC_VOLUME"])
            await _challenge(scenario, workers, left, right, volume)
        else:
            raise ValueError("Unknown science scenario")


if __name__ == "__main__":
    raise SystemExit(
        pytest.main(
            [__file__, "--import-mode=importlib", "--capture=no", *sys.argv[1:]]
        )
    )
