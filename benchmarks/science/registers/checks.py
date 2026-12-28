"""Price checks on empirical alternatives without receiving true allocations."""

import json
import re
from dataclasses import dataclass
from hashlib import sha256
from itertools import combinations
from math import comb, isfinite
from typing import Literal

from science.registers.cohorts import SUBJECTS
from science.registers.cover import solve
from science.registers.decisions import contrast

type Label = Literal["unavailable", "negative", "zero", "positive"]


@dataclass(frozen=True, slots=True)
class Panel:
    """Ordered measurements and complete state codes. No grading fields."""

    pins: tuple[str, ...]
    responses: tuple[float, ...]
    draws: tuple[str, ...]

    def digest(self) -> str:
        """Bind the plan to responses, order, roster and every original occurrence."""
        if (
            len(self.pins) != SUBJECTS
            or len(set(self.pins)) != SUBJECTS
            or any(not re.fullmatch(r"[a-f0-9]{64}", p) for p in self.pins)
            or len(self.responses) != SUBJECTS
            or not all(map(isfinite, self.responses))
            or len(self.draws) != SUBJECTS
            or any(not re.fullmatch(r"[0-4]{128}", s) for s in self.draws)
        ):
            raise ValueError("Invalid booking panel")
        data = json.dumps(
            ["checks-v1", self.pins, self.responses, self.draws],
            allow_nan=False,
        )
        return sha256(data.encode("ascii")).hexdigest()


@dataclass(frozen=True, slots=True)
class Plan:
    """One finite separating set, with the original 128 conditional alternatives."""

    digest: str
    alternatives: tuple[tuple[int, Label], ...]
    selected: tuple[int, ...]
    discordant: int
    unresolved_fraction: float | None


@dataclass(frozen=True, slots=True)
class Diagnostic:
    """Post-selection audit, restricted even if a projection is consistent."""

    represented: bool
    projected: Label | None
    target: Label


def budget(plan: Plan | None) -> tuple[int | None, int | None]:
    """Keep the original slot even when optimality could not be verified."""
    if plan is None:
        return None, None
    checks = len(plan.selected)
    return checks, SUBJECTS - checks


def classify(value: float | None) -> Label:
    """Describe only the raw empirical sign, with no practical threshold."""
    if value is None:
        return "unavailable"
    if not isfinite(value):
        raise ValueError("Invalid effect")
    if value == 0:
        return "zero"
    return "positive" if value > 0 else "negative"


def _mask(assignment: tuple[int, ...]) -> int:
    return sum(v << i for i, v in enumerate(assignment))


def design(panel: Panel) -> Plan:
    """Separate discordant occurrences, counting repeats in the random baseline."""
    digest = panel.digest()
    alternatives: list[tuple[int, Label]] = []
    for ordinal in range(128):
        assigned = tuple(int(row[ordinal] in ("0", "1")) for row in panel.draws)
        alternatives.append(
            (_mask(assigned), classify(contrast(assigned, panel.responses)))
        )
    masks = tuple(
        u ^ v for (u, a), (v, b) in combinations(alternatives, 2) if a != b
    )
    selected = solve(SUBJECTS, masks)
    k = len(selected)
    baseline = (
        sum(comb(SUBJECTS - m.bit_count(), k) for m in masks)
        / (len(masks) * comb(SUBJECTS, k))
        if masks
        else None
    )
    return Plan(digest, tuple(alternatives), selected, len(masks), baseline)


def grade(panel: Panel, plan: Plan, truth: tuple[int, ...]) -> Diagnostic:
    """Compare frozen checks to the private factual allocation for audit only."""
    if (
        panel.digest() != plan.digest
        or len(truth) != SUBJECTS
        or any(z not in (0, 1) for z in truth)
    ):
        raise ValueError("Foreign roster")
    check = _mask(truth)
    selected = sum(1 << p for p in plan.selected)
    labels: set[Label] = {
        label
        for vector, label in plan.alternatives
        if (vector ^ check) & selected == 0
    }
    if len(labels) > 1:
        raise ValueError("Incomplete separation")
    return Diagnostic(
        any(v == check for v, _ in plan.alternatives),
        next(iter(labels), None),
        classify(contrast(truth, panel.responses)),
    )
