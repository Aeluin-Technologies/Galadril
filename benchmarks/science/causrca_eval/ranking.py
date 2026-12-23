"""Per-run metrics for the causRCA unsupervised protocol."""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Score:
    """All-causes hit and average precision, undefined for abstentions."""

    hit: bool
    ap: float | None


def score(actual: tuple[str, ...], predicted: tuple[str, ...], k: int) -> Score:
    """Score one frozen ranking at one upstream unsupervised cutoff."""
    if type(k) is not int or k not in {1, 3, 5} or not actual:
        raise ValueError("Invalid cutoff or empty ground truth")
    for items in (actual, predicted):
        if len(set(items)) != len(items) or not all(items):
            raise ValueError("Duplicate or empty identifier")
    if not predicted:
        return Score(False, None)
    causes = frozenset(actual)
    hit = causes.issubset(predicted[: len(causes) + k - 1])
    positions = [i for i, name in enumerate(predicted[:k], 1) if name in causes]
    total = sum(i / pos for i, pos in enumerate(positions, 1))
    return Score(hit, total / min(len(causes), k))
