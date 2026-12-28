"""Policy and private reference grading for the registered binary decision."""

from math import isfinite
from statistics import fmean


def choice(score: float) -> int | None:
    """Apply symmetric loss to a score or frequency without breaking a tie."""
    if not 0 <= score <= 1:
        raise ValueError("Invalid linkage score")
    return None if score == 0.5 else int(score > 0.5)


def validate_order(expected: tuple[str, ...], actual: tuple[str, ...]) -> None:
    """Reject partial, substituted, reordered and duplicate rosters."""
    if not expected or actual != expected or len(set(actual)) != len(actual):
        raise ValueError("Inconsistent booking roster")


def contrast(
    assigned: tuple[int | None, ...], responses: tuple[float, ...]
) -> float | None:
    """Grade the empirical complete-cohort contrast for one assignment."""
    if (
        len(assigned) != len(responses)
        or any(i not in (0, 1, None) for i in assigned)
        or not all(isfinite(y) for y in responses)
    ):
        raise ValueError("Invalid cohort")
    if None in assigned or 0 not in assigned or 1 not in assigned:
        return None

    def mean(group: int) -> float:
        return fmean(
            y for z, y in zip(assigned, responses, strict=True) if z == group
        )

    return mean(1) - mean(0)


def loss(estimate: float | None) -> float:
    """Charge the full unit loss on abstention at the prespecified effect."""
    if estimate is None:
        return 1.0
    if not isfinite(estimate):
        raise ValueError("Invalid conditional estimate")
    return min(abs(estimate - 1.0), 1.0) ** 2
