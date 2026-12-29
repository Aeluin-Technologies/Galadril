"""Controlled, outcome-blind resolution of a complete synthetic block."""

import subprocess
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from time import perf_counter_ns

from science.cooperation.projection import Mandate, Projected, Roster, project
from science.registers.flat import Flat
from science.registers.provider import Provider
from science.registers.triad_reader import Evidence, link, requests

_PROJECTION = "platform/eskg/gol/register_profile"
_HISTORY = "benchmarks/science/cooperation/history/audit"


@dataclass(frozen=True, slots=True)
class Prepared:
    """Fixed pre-outcome rosters under each channel combination."""

    rosters: dict[str, Roster]
    mandate: Mandate
    roles: str


@dataclass(frozen=True, slots=True)
class Decisions:
    """All scores and replay data. Never condition a solve on the response."""

    scores: dict[str, tuple[float, ...]]
    evidence: dict[str, tuple[Evidence, ...]]
    wires: dict[str, bytes]
    cost_ns: dict[str, int]
    refusals: dict[str, str]


def _invoke(path: str, data: bytes) -> bytes:
    return subprocess.run(
        [str(Path.cwd() / path)],
        input=data,
        capture_output=True,
        check=True,
        timeout=15,
        env={},
    ).stdout


def prepare(data: Projected) -> Prepared:
    """Verify time and field semantics independently for the whole block."""
    roles = _invoke(_PROJECTION, b"")
    left, right = data.audits
    history = _invoke(_HISTORY, f"{left}\t{right}\n".encode())
    mandate = Mandate.verify(data, roles, history)
    return Prepared(project(data, mandate), mandate, sha256(roles).hexdigest())


def decide(prepared: Prepared, model: Provider, flat: Flat) -> Decisions:
    """Pair every flat arm with a real guarded population solve.

    Common matched and challenged controls are outside the factorial.
    Identical fits pay identical call budgets, even when rosters agree.
    """
    scores: dict[str, tuple[float, ...]] = {}
    evidence: dict[str, tuple[Evidence, ...]] = {}
    wires: dict[str, bytes] = {}
    cost_ns: dict[str, int] = {}
    refusals: dict[str, str] = {}
    for arm, roster in prepared.rosters.items():
        start = perf_counter_ns()
        scores[arm] = tuple(flat.predict(row)[1] for row in roster)
        cost_ns[arm] = perf_counter_ns() - start
        if arm == "matched":
            continue
        scientific = arm + "L"
        start = perf_counter_ns()
        try:
            result = link(requests(roster, model), roster)
        except (OSError, ValueError, subprocess.SubprocessError):
            cost_ns[scientific] = perf_counter_ns() - start
            refusals[scientific] = "provider_error"
            if scientific == "AGEL":
                refusals["exact"] = "provider_error"
            continue
        scores[scientific] = tuple(r.frequencies()[0] for r in result.evidence)
        cost_ns[scientific] = perf_counter_ns() - start
        evidence[scientific] = result.evidence
        if scientific == "AGEL":
            scores["exact"] = tuple(sum(r.exact[:2]) for r in result.evidence)
        wires[scientific] = result.wire
    return Decisions(scores, evidence, wires, cost_ns, refusals)
