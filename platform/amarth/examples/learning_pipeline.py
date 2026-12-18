"""Join simulation, optimization and decision learning in one local pipeline."""

from uuid import UUID

from amarth.decision import calibration
from amarth.decision_contract import RANDOMIZATION, DecisionProtocol
from amarth.decision_memory import Memory, advance
from pareto import NODE, allocate


def cohort(start: int) -> list[dict[str, object]]:
    """Construct disjoint balanced cohorts with opposing conditional effects."""
    return [
        {
            "unit": f"u{start}_{context}_{arm}_{i}",
            "node": NODE,
            "context": context,
            "arm": arm,
            "at_ms": start + i + 1,
            "propensity": 0.5,
            "value": 2 if arm == "reference" else (6 if context == "A" else 0),
        }
        for context in ("A", "B")
        for arm in ("reference", "chosen")
        for i in range(8)
    ]


def main() -> None:
    """Select maximum feasible output, freeze the learned rule and test it once."""
    result = allocate()
    search = result.optimization
    assert search and search.exhaustive
    choice = max(
        (c for c in search.candidates if c.id in search.frontier),
        key=lambda c: c.objectives["production"],
    )
    protocol = DecisionProtocol(
        indicator="output",
        population="trial",
        nodes=(NODE,),
        objective="max",
        threshold=4,
        horizon_ms=1000,
        grace_ms=0,
        design="randomized",
        assumptions=RANDOMIZATION,
        cost_weight=1,
        method="paired_policy",
        method_version="1",
    )
    events: tuple[tuple[int, dict[str, object]], ...] = (
        (1, {"kind": "register", "protocol": protocol.model_dump(mode="json")}),
        (
            2,
            {
                "kind": "approve",
                "candidate": choice.id,
                "reason": "Highest feasible output",
            },
        ),
        (3, {"kind": "execute", "fraction": 1.0, "receipt": "synthetic"}),
        (1003, {"kind": "observe", "rows": cohort(3)}),
        (1004, {"kind": "freeze"}),
        (2004, {"kind": "observe", "rows": cohort(1004)}),
    )
    memory: Memory | None = None
    for timestamp, event in events:
        memory = advance(
            result,
            memory,
            {"version": 1, **event},
            parent=f"{timestamp:064x}",
            request_id=str(UUID(int=timestamp)),
            at_ms=timestamp,
        )
    assert memory and memory.learning and memory.revision and memory.evaluation
    report = memory.evaluation
    assert report.stage == "validation" and report.review == "improved"
    assert report.effect == 1
    flags = tuple(
        protocol.success(row.value)
        for row in memory.samples
        if row.arm == "chosen" and row.at_ms > 1004 and row.value is not None
    )
    benchmark = calibration(0.9, flags)
    assert benchmark.frequency == 0.5 and benchmark.miscalibrated
    print(report.review, report.effect, round(benchmark.brier, 3))


if __name__ == "__main__":
    main()
