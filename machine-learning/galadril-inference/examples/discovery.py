"""Discover large descriptive prevalence gaps in a synthetic population."""

from collections.abc import Mapping

from galadril_inference.common.types import ModelMeta
from galadril_inference.partition import (
    Capabilities,
    Plan,
    Report,
    Snapshot,
    execute,
)
from galadril_inference.partition.discovery import (
    Comparison,
    Detector,
    DiscoveryModel,
    Signal,
)


class PrevalenceGap(DiscoveryModel):
    """Compare each group to its disjoint complement without fitting artifacts."""

    def meta(self) -> ModelMeta:
        return ModelMeta("prevalence-gap", "1")

    def capabilities(self) -> Capabilities:
        return Capabilities(overlap=True)

    def download(self, target_path: str) -> None:
        pass

    def load(self, artifact_path: str) -> None:
        pass

    def cleanup(self) -> None:
        pass

    def detector(
        self, parameters: Mapping[str, float | bool | str]
    ) -> Detector:
        if parameters:
            raise ValueError("No configurable parameters")
        return Detector(
            method="prevalence",
            evaluation="descriptive",
            assumptions="One independent Boolean observation per unit",
            min_rows=2,
            min_reference=2,
            kind="score",
            phenomenon="gap",
        )

    def compare(self, comparison: Comparison) -> Signal:
        sample = comparison.work.rows
        rest = comparison.reference
        gap = sum(row["event"] is True for row in sample) / len(sample) - sum(
            row["event"] is True for row in rest
        ) / len(rest)
        return Signal(
            value=gap,
            threshold=0.5,
            active=gap >= 0.5,
            priority=abs(gap),
            evidence={"support": float(len(sample))},
        )


def main() -> None:
    """Check both directions of the contrast and the serialized report."""
    plan = Plan.model_validate(
        {
            "features": ["event"],
            "version": "1",
            "axes": [{"field": "group", "kind": "category"}],
            "discovery": {"series": "synthetic"},
        }
    )
    snapshot = Snapshot.model_validate(
        [{"event": i < 3 or i == 4, "group": i // 4} for i in range(8)]
    )
    report = execute(PrevalenceGap(), plan, snapshot)
    assert Report.model_validate_json(report.model_dump_json()) == report
    scan = report.discovery
    assert scan and scan.family_size == 2
    contrasts = sorted((f.value, f.active) for f in scan.findings)
    assert contrasts == [(-0.5, False), (0.5, True)]
    print(contrasts)


if __name__ == "__main__":
    main()
