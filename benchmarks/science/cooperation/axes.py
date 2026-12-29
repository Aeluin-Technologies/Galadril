"""Paired selectors for the exposed replay, before outcome release."""

from collections.abc import Mapping

from science.cooperation.factorial import ARMS
from science.cooperation.matched.scores import Scores
from science.cooperation.seal import NAMES, Block

GRID: tuple[str, ...] = ("A", "AG", "AE", "AGE")
BATCHES = (
    NAMES,
    tuple(
        f"{k}_{variant}"
        for k in GRID
        for variant in ("direct", "flat", "exact")
    ),
    tuple("same_" + arm for arm in ARMS),
)
EXPERIMENT = tuple(name for group in BATCHES for name in group)


def verify_order(
    group: tuple[str, ...], count: int, observations: list[tuple[int, str]]
) -> None:
    """Reject missing, repeated or out-of-turn fits before any grading."""
    if group not in BATCHES or not 1 <= count <= 200:
        raise ValueError("Invalid dispatch plan")
    expected = [
        (index, group[(index + position) % len(group)])
        for index in range(count)
        for position in range(len(group))
    ]
    if observations != expected:
        raise ValueError("Incomplete or reordered acknowledgements")


def selectors(
    block: Block, evidence: Mapping[str, Scores], common: Mapping[str, Scores]
) -> dict[str, tuple[float, ...]]:
    """Bind all decisions to one panel with a flat same-law reference."""
    block.verify(block.source)
    result = block.scores.copy()
    if set(evidence) != {k for k in GRID if k + "L" in result}:
        raise ValueError("Missing or fabricated solver decision")
    for name, row in evidence.items():
        if row.empirical != result[name + "L"]:
            raise ValueError("Altered draw frequency")
        result[name + "_direct"] = row.direct
        result[name + "_flat"] = row.flat
        result[name + "_exact"] = row.exact
    if set(common) != (set(GRID) if "AGE" in evidence else set()):
        raise ValueError("Incomplete shared delivery")
    for name, row in common.items():
        if row != evidence["AGE"] or row.exact != result.get("exact"):
            raise ValueError("Differences under identical information")
        result["same_" + name] = row.flat
        result["same_" + name + "L"] = row.empirical
    return result
