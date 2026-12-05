"""Checks the comparable cohort milestones emitted by the lifecycle benchmark."""

import sys

import pytest
from pipeline_timing import CohortTiming


def test_cohort_throughput_uses_durability_milestone() -> None:
    timing = CohortTiming(observations=240, started=5, durable=17, verified=25)

    assert timing.report() == {
        "observations": 240,
        "durable_seconds": 12,
        "verified_seconds": 20,
        "observations_per_second_to_durability": 20,
    }


@pytest.mark.parametrize("durable, verified", [(4, 25), (5, 25), (17, 16)])
def test_cohort_timing_rejects_misordered_milestones(
    durable: float, verified: float
) -> None:
    with pytest.raises(ValueError, match="Invalid cohort timing"):
        CohortTiming(
            observations=240, started=5, durable=durable, verified=verified
        )


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, *sys.argv[1:]]))
