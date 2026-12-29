"""Outcome-blind transport of an authorized five-state measurement law.

One source, 24 independent bookings conditional on one unknown quality.
The resulting mixture couples the bookings. It is a synthetic downstream
calculation and does not issue a revised LI receipt or prove calibration.
"""

from dataclasses import dataclass
from functools import cache
from math import fsum, isclose

import numpy as np
from numpy.polynomial.legendre import leggauss
from science.cooperation.matched.scores import compare
from science.registers.cohorts import SUBJECTS
from science.registers.triad_reader import Evidence, Request
from science.registers.triads import Booking

type Vector = tuple[float, ...]
type Law = tuple[tuple[float, Vector], ...]
type Array = np.ndarray[tuple[int, ...], np.dtype[np.float64]]

_NODES = 109
_TOLERANCE = 1e-10
# Rejection-only copy of triad_reader.link's pinned 000..111 surface.
# The trusted caller supplies predictions separately from this table.
_REFERENCE = (
    0.010357048545708876,
    0.47049336148085696,
    0.36076410635958883,
    0.9795570783601855,
    0.21040614931686416,
    0.9576710894033148,
    0.9349385547911037,
    0.9991810446801976,
)


def _valid(row: Vector) -> bool:
    return len(row) == SUBJECTS and all(0 <= p <= 1 for p in row)


@dataclass(frozen=True, slots=True)
class Calibration:
    """Uniform-quality mixture in increasing order of quadrature nodes.

    Each law entry holds one roster weight and all conditional 01 scores.
    Scores marginalize this shared law. Quality is its mean. Fixed uses
    q=.8 and independent integrates one separate quality per booking.
    Neither control changes the prior over partitions.
    """

    law: Law
    scores: Vector
    quality: float
    fixed: Vector
    independent: Vector

    def __post_init__(self) -> None:
        if (
            len(self.law) != _NODES
            or not 0 <= self.quality <= 1
            or not all(
                _valid(v) for v in (self.scores, self.fixed, self.independent)
            )
            or any(not 0 < w <= 1 or not _valid(v) for w, v in self.law)
            or not isclose(
                fsum(w for w, _ in self.law), 1, abs_tol=_TOLERANCE, rel_tol=0
            )
        ):
            raise ValueError("Invalid quality mixture")
        nodes, _, _ = _grid()
        mean = fsum(
            q * w for q, (w, _) in zip(_vector(nodes), self.law, strict=True)
        )
        if abs(mean - self.quality) > _TOLERANCE or any(
            abs(fsum(w * v[i] for w, v in self.law) - score) > _TOLERANCE
            for i, score in enumerate(self.scores)
        ):
            raise ValueError("Inconsistent quality moments")


@cache
def _grid() -> tuple[Array, Array, Array]:
    """Tabulate all eight measurement patterns without retaining roster data."""
    x, w = leggauss(_NODES)
    nodes = (x + 1) * 0.5
    weights = w * 0.5
    q = np.append(nodes, 0.8)
    # Agreement contributes 1+(K-1)q and disagreement contributes 1-q.
    table = np.stack(
        [
            (1 + (7 if i & 4 else -1) * q)
            * (1 + (15 if i & 2 else -1) * q)
            * (1 + (31 if i & 1 else -1) * q)
            for i in range(8)
        ]
    )
    for value in (nodes, weights, table):
        value.setflags(write=False)
    return nodes, weights, table


def _inputs(
    rows: tuple[Booking, ...], batch: tuple[Request, ...]
) -> tuple[Array, Array, Array]:
    """Bind each received logit to the independently supplied comparison roots."""
    _, _, table = _grid()
    indices: list[tuple[int, int, int]] = []
    aliases: set[str] = set()
    for row, item in zip(rows, batch, strict=True):
        pairs = row.pairs()
        for pair in pairs:
            pair.validate_measurement()
            aliases.add(pair.alias)
        if (
            item.roots != tuple(pair.pin() for pair in pairs)
            or item.anchor.pin != row.pin()
        ):
            raise ValueError("Misaligned measurement roots")
        bits = row.fields()
        a, b, c = (
            4 * bits[i] + 2 * bits[i + 1] + bits[i + 2] for i in (0, 3, 6)
        )
        if (item.anchor.probability, item.second, item.third) != (
            _REFERENCE[a],
            _REFERENCE[b],
            _REFERENCE[c],
        ):
            raise ValueError("Different frozen measurement surface")
        indices.append((a, b, c))
    if len(aliases) != 3 * SUBJECTS:
        raise ValueError("Reused measurement alias")
    direct, left, right = np.asarray(indices, dtype=np.intp).T
    return table[direct], table[left], table[right]


def _transport(
    batch: tuple[Request, ...], evidence: tuple[Evidence, ...]
) -> tuple[Array, Array, Array, Array]:
    """Cancel the old pair odds once per linked edge in each exact state.

    Dividing by the unlinked mass also cancels each booking's original
    normalizer. This constant is independent of q, so no evidence is lost.
    """
    coefficients: list[Vector] = []
    for item, record in zip(batch, evidence, strict=True):
        a, b, c = (
            p / (1 - p)
            for p in (item.anchor.probability, item.second, item.third)
        )
        common, direct, left, right, none = record.exact
        coefficients.append(
            (
                common / (none * a * b * c),
                direct / (none * a),
                left / (none * b),
                right / (none * c),
            )
        )
    values = np.asarray(coefficients, dtype=np.float64)
    return values[:, 0:1], values[:, 1:2], values[:, 2:3], values[:, 3:4]


@dataclass(frozen=True, slots=True)
class _Mixture:
    weights: Array
    conditional: Array
    scores: Array
    independent: Array
    quality: float


def _integrate(owner: Array, total: Array) -> _Mixture:
    """Integrate products of complete booking normalizers before marginalizing."""
    nodes, base, _ = _grid()
    # Degree <= 9*24, or 217 including the first moment. Each unscaled
    # normalizer lies between 1 and 2*4096**3 + 3*4096 + 1 up to roundoff.
    # Their 24-fold product therefore fits in binary64 without scaling.
    mass = base * np.prod(total[:, :_NODES], axis=0)
    weights = mass / np.sum(mass)
    conditional = owner / total
    return _Mixture(
        weights,
        conditional,
        conditional[:, :_NODES] @ weights,
        (owner[:, :_NODES] @ base) / (total[:, :_NODES] @ base),
        float(nodes @ weights),
    )


def _check(actual: _Mixture, analytic: _Mixture) -> None:
    for a, b in (
        (actual.weights, analytic.weights),
        (actual.conditional, analytic.conditional),
        (actual.scores, analytic.scores),
        (actual.independent, analytic.independent),
    ):
        if not np.allclose(a, b, rtol=0, atol=_TOLERANCE):
            raise ValueError(
                "Quality mixture disagrees with direct integration"
            )
    if not isclose(
        actual.quality, analytic.quality, abs_tol=_TOLERANCE, rel_tol=0
    ):
        raise ValueError("Posterior mean quality mismatch")


def _vector(values: Array) -> Vector:
    return tuple(float(value) for value in values.flat)


def calibrate(
    rows: tuple[Booking, ...],
    batch: tuple[Request, ...],
    evidence: tuple[Evidence, ...],
    wire: bytes,
) -> Calibration:
    """Transport a complete verified T1 exchange under a shared uniform quality.

    The caller authorizes this roster and seals the original transfer.
    No outcomes, memberships, regime labels or additional samples enter.
    All three edge observations use disjoint fields in 01, 02, 12 order.

    Raises:
        ValueError: A measurement, transfer, mixture or parity check fails.
    """
    _ = compare(wire, batch, evidence)
    a, b, c = _inputs(rows, batch)
    common, direct, left, right = _transport(batch, evidence)
    owner = common * a * b * c + direct * a
    result = _integrate(owner, owner + left * b + right * c + 1)
    reference = 2 * a * b * c + a
    _check(result, _integrate(reference, reference + b + c + 1))
    law = tuple(
        (weight, _vector(result.conditional[:, i]))
        for i, weight in enumerate(_vector(result.weights))
    )
    return Calibration(
        law,
        _vector(result.scores),
        result.quality,
        _vector(result.conditional[:, -1]),
        _vector(result.independent),
    )
