"""One conditional exposure roster per draw, preserving original multiplicities."""

import re
from dataclasses import dataclass

from science.registers.cohorts import SUBJECTS
from science.registers.estimation import Fit, fit


@dataclass(frozen=True, slots=True)
class Sensitivity:
    """Lookup the conditional fit of occurrence i as fits[order[i]]."""

    fits: tuple[Fit, ...]
    order: tuple[int, ...]
    missing: int


def conditional(
    draws: tuple[str, ...], responses: tuple[float, ...]
) -> Sensitivity:
    """Deduplicate identical exposure vectors only inside this one response roster.

    Codes 0 and 1 map to 000 and 001. Both assign the receipt to the index.
    Labels remain local to each booking even at the same draw ordinal.
    """
    if (
        len(draws) != SUBJECTS
        or len(responses) != SUBJECTS
        or any(not re.fullmatch(r"[0-4]{128}", s) for s in draws)
    ):
        raise ValueError("Incomplete partition panel")
    groups: dict[tuple[int, ...], int] = {}
    order: list[int] = []
    for world in zip(*draws, strict=True):
        assignment = tuple(int(state in ("0", "1")) for state in world)
        order.append(groups.setdefault(assignment, len(groups)))
    fits = tuple(fit(assignment, responses) for assignment in groups)
    missing = sum(fits[index].amarth is None for index in order)
    return Sensitivity(fits, tuple(order), missing)
