"""Measure partition execution including grouping, fan-in, hashing and validation."""

from statistics import median, quantiles
from time import perf_counter_ns

from galadril_inference.models.statistics import RobustLocation
from galadril_inference.partition.contracts import Plan, Report, Snapshot
from galadril_inference.partition.execution import Memo, execute


def main() -> None:
    """Compare equivalent full recomputation and a one-row update on a warm worker."""
    rows = [{"group": str(i % 64), "x": (i * 7919) % 1009} for i in range(8192)]
    snapshots = [
        Snapshot.model_validate([*rows[:-1], {"group": "63", "x": x}])
        for x in (13, 19)
    ]
    model = RobustLocation()
    plan = Plan.model_validate(
        {
            "version": "1.0.0",
            "axes": [{"kind": "category", "field": "group"}],
            "features": ["x"],
            "batch": 4,
        }
    )
    baseline = [execute(model, plan, rows) for rows in snapshots]
    for workers, incremental in ((1, False), (4, False), (4, True)):
        timings: list[float] = []
        memo = Memo()
        policy = plan.model_copy(update={"workers": workers})
        for i in range(31):
            start = perf_counter_ns()
            report = execute(
                model,
                policy,
                snapshots[i % 2],
                memo=memo if incremental else None,
            )
            duration = (perf_counter_ns() - start) / 1e6
            expected = baseline[i % 2]
            if (
                report.nodes != expected.nodes
                or report.aggregate != expected.aggregate
            ):
                raise ValueError("Non-equivalent result")
            if i:
                timings.append(duration)
        if incremental and memo.hits != 63:
            raise ValueError(
                "Incremental execution missed an unchanged partition"
            )
        p95 = quantiles(timings, n=20, method="inclusive")[-1]
        print(
            f"rows=8192 partitions=65 workers={workers} reused={memo.hits} n={len(timings)} p50_ms={median(timings):.2f} p95_ms={p95:.2f} rows_s={8192000 / median(timings):.0f}"
        )


def measure_join() -> None:
    """Compare independent cuts with reconstruction from two serialized reports."""
    sample = Snapshot.model_validate(
        [
            {"a": str(i % 8), "b": str(i // 8 % 8), "x": (i * 7919) % 1009}
            for i in range(8192)
        ]
    )
    plan = Plan.model_validate(
        {
            "version": "1.0.0",
            "features": ["x"],
            "crossed": True,
            "axes": [
                {"kind": "category", "field": name} for name in ("a", "b")
            ],
        }
    )
    expected = execute(RobustLocation(), plan, sample)
    parents = [
        node.key
        for node in expected.nodes
        if node.depth == 1 and node.decision == "split"
    ]
    if len(parents) != 8 or len(expected.nodes) != 81:
        raise ValueError("Unexpected crossed frontier")
    cuts: list[bytes] = []
    for side in (0, 1):
        choices = {key: "keep" for key in parents[side::2]}
        request = Plan.model_validate(
            {**plan.model_dump(), "overrides": choices}
        )
        branch = execute(RobustLocation(), request, sample)
        cuts.append(branch.model_dump_json().encode())
    for merge in (False, True):
        timings: list[float] = []
        for iteration in range(31):
            memo = Memo()
            start = perf_counter_ns()
            prior = (
                tuple(Report.model_validate_json(payload) for payload in cuts)
                if merge
                else None
            )
            result = execute(
                RobustLocation(), plan, sample, memo=memo, prior=prior
            )
            duration = (perf_counter_ns() - start) / 1e6
            if result != expected or memo.hits != (81 if merge else 0):
                raise ValueError("Inconsistent branch join")
            if iteration:
                timings.append(duration)
        p95 = quantiles(timings, n=20, method="inclusive")[-1]
        print(
            f"crossed rows=8192 partitions=81 branches={2 if merge else 0} reused={81 if merge else 0} n={len(timings)} p50_ms={median(timings):.2f} p95_ms={p95:.2f}"
        )


if __name__ == "__main__":
    main()
    measure_join()
