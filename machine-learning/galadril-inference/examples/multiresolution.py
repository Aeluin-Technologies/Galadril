"""Adaptively refine noisy sites, then replay an independently authorized cut."""

from galadril_inference.models.statistics import RobustLocation
from galadril_inference.partition import (
    Capabilities,
    Estimate,
    Memo,
    Plan,
    Report,
    Snapshot,
    Work,
    execute,
)


class RangeDetector(RobustLocation):
    """Use the sample range as a deterministic diagnostic for median estimates."""

    def capabilities(self) -> Capabilities:
        """Keep the parent model's batching, overlap and aggregation guarantees."""
        return (
            super()
            .capabilities()
            .model_copy(update={"refinement": "sample_range"})
        )

    def estimate(self, batch: tuple[Work, ...]) -> tuple[Estimate, ...]:
        """Retain the median and its loss, replacing only the split diagnostic."""
        results: list[Estimate] = []
        for work, fitted in zip(batch, super().estimate(batch), strict=True):
            (feature,) = work.features
            values: list[float] = []
            for row in work.rows:
                value = row[feature]
                if isinstance(value, bool) or not isinstance(
                    value, (int, float)
                ):
                    raise ValueError("Expected numeric readings")
                values.append(float(value))
            results.append(
                fitted.model_copy(
                    update={"heterogeneity": max(values) - min(values)}
                )
            )
        return tuple(results)


def main() -> None:
    """Check that the quiet site stays whole and overlapping windows preserve the median."""
    model = RangeDetector()
    snapshot = Snapshot.model_validate(
        [
            {"site": site, "t": tick, "reading": value}
            for site, values in (("quiet", (4, 4, 4)), ("variable", (0, 6, 12)))
            for tick, value in enumerate(values)
        ]
    )
    plan = Plan.model_validate(
        {
            "version": "1.0.0",
            "features": ["reading"],
            "batch": 2,
            "workers": 2,
            "policy": {"heterogeneity": 5},
            "axes": [
                {"field": "site", "kind": "category"},
                {"field": "t", "kind": "time", "width": 2, "stride": 1},
            ],
        }
    )
    memo = Memo()
    initial = execute(model, plan, snapshot, memo=memo, scope="example")
    assert initial.aggregate["location"] == 4
    assert {
        node.label: node.decision for node in initial.nodes if node.depth == 1
    } == {"quiet": "keep", "variable": "split"}
    assert sorted(n.size for n in initial.nodes if n.depth == 2) == [1, 1, 2, 2]
    restored = Report.model_validate_json(initial.model_dump_json())
    assert execute(model, plan, snapshot, prior=restored) == initial
    assert execute(model, plan, snapshot, memo=memo, scope="example") == initial
    assert memo.hits == len(initial.nodes) == 7
    print("median", initial.aggregate["location"], "reused", memo.hits)
    print(initial.replay_digest)


if __name__ == "__main__":
    main()
