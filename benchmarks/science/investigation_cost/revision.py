"""Paired full reconstruction and retained-history scalar investigations."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from itertools import pairwise
from random import Random
from time import perf_counter_ns

from amarth.observations import Observation, ObservationWindow
from amarth.study import (
    Investigation,
    Report,
    investigate,
    plan_revision,
    replay_revision,
)

type History = tuple[ObservationWindow, ...]
type Documents = tuple[str, ...]


def history(seed: int) -> History:
    """Generate five disjoint, equally priced windows on a common random tape."""
    rng = Random(seed)
    windows: list[ObservationWindow] = []
    step = timedelta(seconds=1)
    start = datetime(2026, 1, 1, tzinfo=UTC)
    for depth, slope in enumerate((2, 2, 2, -2, -2)):
        rows: list[Observation] = []
        for tick in range(64):
            z = rng.gauss(0, 1)
            x = z + rng.gauss(0, 1)
            y = z + slope * x + rng.gauss(0, 1)
            rows.append(
                Observation(
                    observation_id=f"{seed}-{depth}-{tick}",
                    graph_node_id="unit",
                    observed_at=start + tick * step,
                    observation_type="panel",
                    scalar_values={"z": z, "x": x, "y": y},
                )
            )
        end = start + len(rows) * step
        windows.append(
            ObservationWindow(
                start=start, end=end, bucket=step, observations=tuple(rows)
            )
        )
        start = end
    return tuple(windows)


def _key(document: str) -> str:
    return sha256(document.encode()).hexdigest()


def _issue(window: ObservationWindow, parent: str | None) -> str:
    assumptions = (
        "causal_sufficiency",
        "linear_additive",
        "independent_errors",
    )
    plan = Investigation.model_validate(
        {
            "version": 1,
            "variables": [{"name": n, "feature": f"panel.{n}"} for n in "zxy"],
            "treatment": "x",
            "outcome": "y",
            "control": -0.5,
            "intervention": 0.5,
            "resamples": 32,
            "previous_run": _key(parent) if parent is not None else None,
            "graphs": [
                {
                    "name": name,
                    "assumptions": assumptions,
                    "latent": latent,
                    "edges": [
                        {"source": source, "target": target}
                        for source, target in (
                            (cause, "x"),
                            (cause, "y"),
                            ("x", "y"),
                        )
                    ],
                }
                for name, cause, latent in (
                    ("adjusted", "z", ()),
                    ("hidden", "u", ("u",)),
                )
            ],
        }
    )
    guide = (
        plan_revision(plan, window.bucket.total_seconds(), parent)
        if parent is not None
        else None
    )
    report = investigate(
        plan,
        window,
        predecessor=guide.predecessor if guide else None,
        revision_plan=guide,
    )
    if not any(
        row.graph == "adjusted"
        and row.kind == "total"
        and row.status == "estimated"
        for row in report.records
    ):
        raise ValueError("Missing adjusted estimate")
    if not any(
        row.graph == "hidden"
        and row.status == "abstained"
        and row.detail == "latent_backdoor_not_excluded"
        for row in report.records
    ):
        raise ValueError("Missing latent backdoor refusal")
    return report.model_dump_json()


def compare(expected: Documents, actual: Documents) -> None:
    """Reject any difference, including a stale intermediate with correct final bytes."""
    if not expected or actual != expected:
        raise ValueError("Missing or divergent study history")


@dataclass(frozen=True, slots=True)
class Chain:
    """Issued documents with per-request latency and transition replay cost."""

    documents: Documents
    elapsed_ns: tuple[int, ...]
    replay_ns: tuple[int, ...]
    study_calls: int


def run(windows: History, *, retain: bool) -> Chain:
    """Refit every new window and replay every prefix under one offline strategy."""
    if len(windows) != 5:
        raise ValueError("Expected five consecutive windows")
    issued: Documents = ()
    elapsed: list[int] = []
    checks: list[int] = []
    calls = 0
    for depth in range(len(windows)):
        start = perf_counter_ns()
        prefix = issued if retain else ()
        for window in windows[len(prefix) : depth + 1]:
            prefix += (_issue(window, prefix[-1] if prefix else None),)
            calls += 1
        replay = perf_counter_ns()
        if issued:
            compare(issued, prefix[:-1])
        Report.model_validate_json(next(iter(prefix)), strict=True)
        for parent, child in pairwise(prefix):
            replay_revision(_key(parent), parent, child)
        issued = prefix
        finish = perf_counter_ns()
        elapsed.append(finish - start)
        checks.append(finish - replay)
    return Chain(issued, tuple(elapsed), tuple(checks), calls)
