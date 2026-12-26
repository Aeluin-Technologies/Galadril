"""Fixed resource limits for one matched retrieval attempt."""

from dataclasses import dataclass
from math import isfinite
from typing import Literal

type Role = Literal["document", "auxiliary", "generated"]

INGESTION = 1800
QUERY = 30
MEMORY = 6 << 30
CONTROLLER_RESERVATION = 512 << 20
THREADS = 4
SCRATCH = 128 << 20
TOKENS: dict[Role, int] = {
    "document": 1 << 21,
    "auxiliary": 1 << 21,
    "generated": 131072,
}


class BudgetError(RuntimeError):
    """The attempted operation exceeded a cap or cannot be measured."""


@dataclass(frozen=True, slots=True)
class Report:
    """Sequential provenance cost, including inherited feature generation."""

    ingestion_s: float
    query_s: float
    cpu_s: float
    peak_rss_bytes: int
    peak_metal_bytes: int
    peak_threads: int
    peak_scratch_bytes: int
    document: int
    auxiliary: int
    generated: int
    controller_cpu_s: float
    worker_cpu_s: float
    samples: int
    max_gap_s: float
    complete: bool
    controller_reservation_bytes: int = 0

    def validate(self) -> None:
        """Reject invalid or over-budget immutable feature receipts."""
        if self.complete is not True:
            raise BudgetError("incomplete")
        for duration in (
            self.max_gap_s,
            self.ingestion_s,
            self.query_s,
            self.cpu_s,
            self.controller_cpu_s,
            self.worker_cpu_s,
        ):
            if (
                type(duration) not in (int, float)
                or not isfinite(duration)
                or duration < 0
            ):
                raise BudgetError("duration")
        if self.cpu_s != self.controller_cpu_s + self.worker_cpu_s:
            raise BudgetError("cpu")
        if self.ingestion_s > INGESTION or self.query_s > QUERY:
            raise BudgetError("timeout")
        for value in (self.peak_rss_bytes, self.peak_threads, self.samples):
            if type(value) is not int or value <= 0:
                raise BudgetError("sample")
        if (
            type(self.controller_reservation_bytes) is not int
            or self.controller_reservation_bytes
            not in (0, CONTROLLER_RESERVATION)
            or self.peak_rss_bytes < self.controller_reservation_bytes
        ):
            raise BudgetError("reservation")
        if type(self.peak_metal_bytes) is not int or self.peak_metal_bytes < 0:
            raise BudgetError("metal")
        if self.peak_rss_bytes + self.peak_metal_bytes > MEMORY:
            raise BudgetError("memory")
        if self.peak_threads > THREADS:
            raise BudgetError("threads")
        if (
            type(self.peak_scratch_bytes) is not int
            or not 0 <= self.peak_scratch_bytes <= SCRATCH
        ):
            raise BudgetError("scratch")
        counters: dict[Role, int] = {
            "document": self.document,
            "auxiliary": self.auxiliary,
            "generated": self.generated,
        }
        for role, value in counters.items():
            if type(value) is not int or not 0 <= value <= TOKENS[role]:
                raise BudgetError(role)
