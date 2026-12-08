"""Comparable wall-clock milestones for the empirical pipeline cohorts."""

from __future__ import annotations

from dataclasses import dataclass
from math import isfinite
from typing import TypedDict


class CohortReport(TypedDict):
    """Stores only aggregated counts and wall-clock measurements."""

    observations: int
    durable_seconds: float
    verified_seconds: float
    observations_per_second_to_durability: float


@dataclass(frozen=True, slots=True)
class CohortTiming:
    """Measures one cohort from upload start through durability and verification."""

    observations: int
    started: float
    durable: float
    verified: float

    def __post_init__(self) -> None:
        if (
            self.observations <= 0
            or not all(
                isfinite(x) for x in (self.started, self.durable, self.verified)
            )
            or not self.started < self.durable <= self.verified
        ):
            raise ValueError("Invalid cohort timing")

    def report(self) -> CohortReport:
        """Returns elapsed durations and effective throughput to durability."""
        durable_seconds = self.durable - self.started
        return {
            "observations": self.observations,
            "durable_seconds": durable_seconds,
            "verified_seconds": self.verified - self.started,
            "observations_per_second_to_durability": self.observations
            / durable_seconds,
        }
