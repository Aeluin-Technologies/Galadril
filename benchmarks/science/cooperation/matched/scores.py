"""Ancillary ablations on one trusted, outcome-blind synthetic roster."""

from dataclasses import dataclass
from math import fsum, isclose

from science.cooperation.verification.receipt import verify
from science.registers.cohorts import SUBJECTS
from science.registers.triad_reader import Evidence, Request

type Vector = tuple[float, ...]


@dataclass(frozen=True, slots=True)
class Scores:
    """Ordered ownership scores for one complete 24-booking comparison.

    Direct preserves the anchor model. Flat integrates all five states using
    the same three observations as LI. Empirical uses whole-state frequencies.
    Exact is the ownership marginal of the LI exhaustive control.
    """

    direct: Vector
    flat: Vector
    empirical: Vector
    exact: Vector

    def __post_init__(self) -> None:
        for vector in (self.direct, self.flat, self.empirical, self.exact):
            if len(vector) != SUBJECTS or not all(0 <= p <= 1 for p in vector):
                raise ValueError("Invalid matched score vector")
        if not all(
            isclose(p, q, rel_tol=0.0, abs_tol=1e-12)
            for p, q in zip(self.flat, self.exact, strict=True)
        ):
            raise ValueError("Flat and exhaustive ownership disagree")


def _flat(request: Request) -> float:
    # Multiply all five odds weights by (1-a)(1-b)(1-c) for probabilities
    # a, b and c. This computation does not consult the LI state masses.
    a, b, c = request.anchor.probability, request.second, request.third
    joined = 2 * a * b * c + a * (1 - b) * (1 - c)
    separate = (1 - a) * fsum((b * (1 - c), (1 - b) * c, (1 - b) * (1 - c)))
    return joined / (joined + separate)


def compare(
    wire: bytes,
    requests: tuple[Request, ...],
    evidence: tuple[Evidence, ...],
) -> Scores:
    """Verify one full T1 batch before deriving any comparison scores.

    The caller must independently bind these trusted requests to authorized
    projections and the response to the sealed exchange. Receipt consistency
    alone cannot establish that trust or the quality of the logistic model.

    Raises:
        ValueError: If the roster, transfer, evidence or exact check fails.
    """
    if len(requests) != SUBJECTS:
        raise ValueError("Expected one complete booking roster")
    verify(wire, requests, evidence)
    return Scores(
        direct=tuple(item.anchor.probability for item in requests),
        flat=tuple(_flat(item) for item in requests),
        empirical=tuple(record.frequencies()[0] for record in evidence),
        exact=tuple(sum(record.exact[:2]) for record in evidence),
    )
