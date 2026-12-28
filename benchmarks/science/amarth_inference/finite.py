"""Exact finite-population controls for the preregistered identification panel."""

from collections.abc import Iterator
from dataclasses import dataclass
from fractions import Fraction
from itertools import product
from math import isfinite
from struct import pack

Risk = tuple[Fraction, Fraction, Fraction]
Counts = tuple[int, ...]
Cell = tuple[int, int, int, int, int]

BITS = (0, 1)
CELLS: tuple[Cell, ...] = tuple(product(BITS, BITS, BITS, BITS, BITS))


@dataclass(frozen=True)
class Expected:
    """Ordered result under a fixed graph, population and query."""

    key: str
    values: Risk | None
    primary: bool = False

    def record(self) -> str:
        """Serialize exact rational values without floating-point rounding."""
        status = "primary" if self.primary else "probe"
        result = (
            "obstruction"
            if self.values is None
            else "\t".join(map(str, self.values))
        )
        return f"{self.key}\t{result}\t{status}\n"


def _worlds(mask: int) -> tuple[tuple[int, int, int], ...]:
    """Each active bidirected edge contributes one independent fair bit."""
    off = (-1,)
    return tuple(
        product(
            BITS if mask & 64 else off,
            BITS if mask & 128 else off,
            BITS if mask & 512 else off,
        )
    )


def _laws(mask: int, base: int) -> tuple[Counts, Counts]:
    """Enumerate observational and truncated likelihood numerators.

    A row in the second table is in the world with X set to that row's
    treatment. The two slices each have unit mass after normalization.
    """
    worlds = _worlds(mask)
    factual: list[int] = []
    intervened: list[int] = []
    denominator = 0
    for cell in CELLS:
        b, c, d, x, _ = cell
        observed_weight = 0
        action_weight = 0
        for bd, cd, xy in worlds:
            parents = (
                (bd,),
                (cd,),
                (bd, cd),
                (
                    b if mask & 1 else -1,
                    c if mask & 2 else -1,
                    d if mask & 4 else -1,
                    xy,
                ),
                (
                    b if mask & 8 else -1,
                    c if mask & 16 else -1,
                    d if mask & 32 else -1,
                    x if mask & 256 else -1,
                    xy,
                ),
            )
            terms: list[int] = []
            scale = len(worlds)
            for value, incoming in zip(cell, parents, strict=True):
                active = [p for p in incoming if p >= 0]
                width = base + len(active)
                p = 1 + sum(active)
                terms.append(p if value else width - p)
                scale *= width
            if denominator and scale != denominator:
                raise ValueError("state-dependent SCM denominator")
            denominator = scale
            wb, wc, wd, wx, wy = terms
            without_treatment = wb * wc * wd * wy
            action_weight += without_treatment
            observed_weight += without_treatment * wx
        factual.append(observed_weight)
        intervened.append(action_weight)
    if min(factual) <= 0 or sum(factual) != denominator:
        raise ValueError("nonpositive or unnormalized factual table")
    x_width = base + (mask & 7).bit_count() + bool(mask & 512)
    for level in BITS:
        mass = sum(
            count
            for cell, count in zip(CELLS, intervened, strict=True)
            if cell[3] == level
        )
        if mass * x_width != denominator:
            raise ValueError("truncated intervention table has invalid mass")
    if denominator > (12096 if base == 2 else 35840):
        raise ValueError("law exceeds the preregistered population bound")
    return tuple(factual), tuple(intervened)


def _risks(counts: Counts, x: int, event: int | None) -> Risk:
    """Normalize after summing over hidden bits and unselected covariates."""
    selected = [
        (c, y, w)
        for ((_, c, _, treatment, y), w) in zip(CELLS, counts, strict=True)
        if treatment == x
    ]
    total = sum(w for _, _, w in selected)
    zero = sum(w for c, y, w in selected if event in (None, c) and y == 0)
    one = sum(w for c, y, w in selected if event in (None, c) and y == 1)
    mass = zero + one
    return Fraction(zero, mass), Fraction(one, mass), Fraction(mass, total)


def _analytic(counts: Counts, direct: bool, x: int, event: int | None) -> Risk:
    """Integrate observed risks over baseline strata or use Y unchanged."""
    mass = 0
    successes = Fraction(0)
    for start in range(0, len(CELLS), 4):
        if event is not None and CELLS[start][1] != event:
            continue
        row = counts[start : start + 4]
        mass += sum(row)
        if direct:
            neg, pos = row[2 * x : 2 * x + 2]
            successes += sum(row) * Fraction(pos, pos + neg)
        else:
            successes += row[1] + row[3]
    risk = successes / mass
    return 1 - risk, risk, Fraction(mass, sum(counts))


def _witness(copy_hidden: bool) -> tuple[Counts, Counts]:
    """X copies U and Y copies U or X, with an independent 1/5 flip."""
    observed: list[int] = []
    action: list[int] = []
    for _, _, _, x, y in CELLS:
        weights = tuple(
            4 if y == (u if copy_hidden else x) else 1 for u in BITS
        )
        observed.append(weights[x])
        action.append(sum(weights))
    return tuple(observed), tuple(action)


def _controls(mask: int, base: int) -> tuple[Counts, Counts, Counts | None]:
    if mask & 768 == 768:
        factual, treatment = _witness(False)
        other, hidden = _witness(True)
        if factual != other or min(factual) <= 0:
            raise ValueError("bow witnesses disagree observationally")
        return factual, treatment, hidden
    observed, intervention = _laws(mask, base)
    return observed, intervention, None


def _truth(mask: int, base: int) -> tuple[Counts, list[Expected]]:
    factual, action, alternative = _controls(mask, base)
    entries: list[Expected] = []
    for x, event in product(BITS, (None, 0, 1)):
        level = "all" if event is None else str(event)
        key = f"{mask}:{base}:{x}:{level}"
        primary = base == 2 and x == 1 and event != 0
        values = _risks(action, x, event)
        if alternative is not None:
            rival = _risks(alternative, x, event)
            if (values[1], rival[1]) != (
                Fraction(1 + 3 * x, 5),
                Fraction(1, 2),
            ):
                raise ValueError(f"{key} invalid nonidentification witness")
            entries.append(Expected(key, None, primary))
        else:
            if values != _analytic(factual, bool(mask & 256), x, event):
                raise ValueError(
                    f"{key} analytical and interventional controls disagree"
                )
            entries.append(Expected(key, values, primary))
    return factual, entries


def panel() -> tuple[bytes, list[Expected]]:
    """Pass only ordered observational counts to the native replay tool."""
    tables = bytearray()
    expected: list[Expected] = []
    for mask, base in product(range(1024), (2, 3)):
        factual, entries = _truth(mask, base)
        tables.extend(pack("<32H", *factual))
        expected.extend(entries)
    return bytes(tables), expected


def marginals() -> Iterator[tuple[bytes, Expected]]:
    """Reuse the frozen base-two population and only P(Y | do(X=1))."""
    for mask in range(1024):
        factual, entries = _truth(mask, 2)
        (question,) = (
            entry for entry in entries if entry.key == f"{mask}:2:1:all"
        )
        yield pack("<32H", *factual), question


def compare(expected: Expected, row: str) -> float:
    """Require the exact question, verifier status and both outcome levels."""
    key, *out = row.split()
    if key != expected.key:
        raise ValueError(f"{expected.key} received {key}")
    if expected.values is None:
        if out != ["obstruction"]:
            raise ValueError(f"{key} lacks a verified obstruction")
        return 0.0
    if len(out) != 3:
        raise ValueError(f"{key} lacks a complete verified distribution")
    p0, p1, mass = map(float, out)
    if not all(isfinite(p) and 0 <= p <= 1 for p in (p0, p1, mass)) or not mass:
        raise ValueError(f"{key} invalid probability")
    errors = [
        abs(Fraction(p) - truth)
        for p, truth in zip((p0, p1, mass), expected.values, strict=True)
    ]
    error = max(*errors, abs(Fraction(p0) + Fraction(p1) - 1))
    if error >= Fraction(1, 10**10):
        raise ValueError(f"{key} error {error}")
    return float(error)
