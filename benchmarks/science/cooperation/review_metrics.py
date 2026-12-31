"""Custodian-only paired diagnostics after policies and outcomes are sealed.

The nearest structural state measures simulation damage. It neither identifies
a causal effect nor tests its direction. These diagnostics must never enter
policy selection, scientific evidence, or a subsequent identity update.
"""

from abc import abstractmethod
from collections import Counter
from importlib import import_module
from math import hypot, isfinite, sqrt
from statistics import fmean
from typing import Literal, Protocol, runtime_checkable

from science.cooperation.factorial import lower_bound
from science.cooperation.statistics.quality import Record, report
from scipy.stats import ttest_1samp

type _Decision = Literal["correct", "error", "abstain"]
type _Pair = tuple[Record, Record]


@runtime_checkable
class _Stats(Protocol):
    @abstractmethod
    def binomtest(self, k: int, n: int, *, alternative: str) -> object:
        """Construct the one-sided exact test."""


@runtime_checkable
class _Binomial(Protocol):
    @abstractmethod
    def proportion_ci(self, *, method: str, confidence_level: float) -> object:
        """Return the requested interval for one proportion."""


@runtime_checkable
class _Interval(Protocol):
    @property
    @abstractmethod
    def high(self) -> object:
        """Expose the upper confidence limit."""


def _binomial_interval(events: int, total: int) -> _Interval:
    """Verify the SciPy interface before reading the one-sided limit."""
    stats = import_module("scipy.stats")
    if not isinstance(stats, _Stats):
        raise TypeError("Unavailable binomial test")
    test = stats.binomtest(events, total, alternative="less")
    if not isinstance(test, _Binomial):
        raise TypeError("Missing binomial interval method")
    bounds = test.proportion_ci(method="exact", confidence_level=0.95)
    if not isinstance(bounds, _Interval):
        raise TypeError("Missing upper confidence limit")
    return bounds


def _upper(events: int, total: int) -> float | None:
    """Upper Clopper-Pearson limit for independent, exchangeable harms."""
    if not total:
        return None
    bounds = _binomial_interval(events, total)
    value = bounds.high
    if not isinstance(value, float) or not 0.0 <= value <= 1.0:
        raise ValueError("Invalid upper confidence limit")
    return float(value)


def _student(gains: list[float]) -> tuple[float, float]:
    """Descriptive paired interval, degenerate for a constant difference."""
    if min(gains) == max(gains):
        return gains[0], gains[0]
    bounds = ttest_1samp(gains, popmean=0.0).confidence_interval(
        confidence_level=0.95
    )
    low, high = float(bounds.low), float(bounds.high)
    if not isfinite(low) or not isfinite(high) or low > high:
        raise ValueError("Invalid paired Student interval")
    return low, high


def _answered(row: Record) -> bool:
    return row.estimate is not None and isfinite(row.estimate)


def _decision(row: Record) -> _Decision:
    """Use exact half steps as abstentions, even on a finite answer."""
    value = row.estimate
    if value is None or not isfinite(value) or abs(value) == 0.5:
        return "abstain"
    state = int(value > 0.5) - int(value < -0.5)
    return "correct" if state == row.effect else "error"


def _arm(rows: list[Record]) -> dict[str, object]:
    counts = Counter(map(_decision, rows))
    nulls = Counter(_decision(r) for r in rows if r.effect == 0)
    return {
        **report(rows),
        "correct": counts["correct"],
        "errors": counts["error"],
        "abstentions": counts["abstain"],
        "null_environments": nulls.total(),
        "null_errors": nulls["error"],
        "null_abstentions": nulls["abstain"],
    }


def _damage(pairs: list[_Pair]) -> dict[str, object]:
    transitions = Counter((_decision(a), _decision(b)) for a, b in pairs)
    changed = transitions["correct", "error"]
    lost = transitions["correct", "abstain"]
    harmed = changed + lost
    protected = harmed + transitions["correct", "correct"]
    resolved = transitions["abstain", "correct"]
    mistaken = transitions["abstain", "error"]
    return {
        "initially_correct": protected,
        "correct_to_error": changed,
        "correct_lost": lost,
        "harmed": harmed,
        "harm_rate": harmed / protected if protected else None,
        "harm_upper95": _upper(harmed, protected),
        "errors_corrected": transitions["error", "correct"],
        "errors_lost": transitions["error", "abstain"],
        "abstentions_resolved": resolved + mistaken,
        "abstentions_to_correct": resolved,
        "abstentions_to_error": mistaken,
    }


def _matched_samples(
    pairs: list[_Pair],
) -> tuple[list[tuple[float, float]], list[tuple[float, float]]]:
    """Match finite answers by environment and scores by booking separately."""
    errors: list[tuple[float, float]] = []
    briers: list[tuple[float, float]] = []
    for a, b in pairs:
        x, y = a.estimate, b.estimate
        if x is not None and y is not None and isfinite(x) and isfinite(y):
            errors.append((x - a.effect, y - a.effect))
        if a.scores is not None and b.scores is not None:
            briers.extend(
                ((p - z) ** 2, (q - z) ** 2)
                for z, p, q in zip(
                    a.assignments, a.scores, b.scores, strict=True
                )
            )
    return errors, briers


def _common(pairs: list[_Pair]) -> dict[str, object]:
    """Aggregate paired residuals and Brier losses on their own supports."""
    errors, briers = _matched_samples(pairs)
    summary: dict[str, object] = {
        "common_answers": len(errors),
        "common_bookings": len(briers),
    }
    for i, label in enumerate(("reference", "selected")):
        summary[f"{label}_brier"] = (
            fmean(pair[i] for pair in briers) if briers else None
        )
        rmse = None
        if errors:
            scale = sqrt(len(errors))
            rmse = hypot(*(pair[i] / scale for pair in errors))
            if not isfinite(rmse):
                raise ValueError("Nonfinite common-support error")
        summary[f"{label}_rmse"] = rmse
    return summary


def _compare(pairs: list[_Pair], gains: list[float]) -> dict[str, object]:
    return {
        "loss_gain": fmean(gains),
        "loss_gain_ci95": _student(gains),
        "loss_improved": sum(v > 0 for v in gains),
        "loss_worsened": sum(v < 0 for v in gains),
        "loss_tied": gains.count(0.0),
        "answers_lost": sum(
            _answered(a) and not _answered(b) for a, b in pairs
        ),
        "answers_recovered": sum(
            not _answered(a) and _answered(b) for a, b in pairs
        ),
        **_common(pairs),
        **_damage(pairs),
    }


def _validate_roster(
    name: str, rows: list[Record], reference: list[Record]
) -> None:
    """Check one policy's population against the ordered baseline."""
    if not name.strip() or len(rows) != len(reference):
        raise ValueError("Missing policy or unpaired environments")
    for a, b in zip(reference, rows, strict=True):
        if a.effect != b.effect or a.assignments != b.assignments:
            raise ValueError("Structural truth or ordered roster mismatch")


def _validate(
    arms: dict[str, list[Record]], baseline: str, selected: str
) -> None:
    if selected == baseline or selected not in arms or baseline not in arms:
        raise ValueError("Expected distinct registered policies")
    reference = arms[baseline]
    if len(reference) < 2:
        raise ValueError("Need at least two independent environments")
    if any(row.effect not in (-1, 0, 1) for row in reference):
        raise ValueError("Unsupported simulation truth")
    for name, rows in arms.items():
        _validate_roster(name, rows, reference)


def evaluate(
    arms: dict[str, list[Record]], *, baseline: str, selected: str
) -> dict[str, object]:
    """Grade one sealed population using reference loss minus selected loss.

    Args:
        arms: Complete records in the same authenticated environment and
            roster order. The caller must verify IDs before dropping them.
            Equal truth vectors alone cannot distinguish swapped environments.
        baseline: Preregistered comparator for the sole one-sided gain bound.
        selected: Policy fixed before inspecting any of these outcomes.

    Returns:
        Whole-arm reports and paired contrasts indexed by comparator.
        Refusals and nonfinite estimates retain unit loss. An answer means
        a finite estimate. An effect decision also requires a unique nearest
        simulated state in {-1, 0, 1}. Harm counts initially correct decisions
        replaced by an error or abstention. Its exact upper 95% limit assumes
        IID environments conditional on initial correctness. Student intervals
        are descriptive, unadjusted for multiplicity and potentially outside
        the loss range. The primary Bernstein bound assumes independent pairs.
        No response-level intervals can be inferred from these records.

    Raises:
        ValueError: Ineligible or unmatched population, invalid uncertainty
            calculation or nonfinite aggregate.
        TypeError: Required SciPy inference interface unavailable.
    """
    _validate(arms, baseline, selected)
    summaries = {key: _arm(rows) for key, rows in arms.items()}
    comparisons: dict[str, dict[str, object]] = {}
    chosen = arms[selected]
    primary = [
        a.loss - b.loss for a, b in zip(arms[baseline], chosen, strict=True)
    ]
    for name, rows in arms.items():
        if name != selected:
            pairs = list(zip(rows, chosen, strict=True))
            comparisons[name] = _compare(
                pairs, [a.loss - b.loss for a, b in pairs]
            )
    return {
        "baseline": baseline,
        "selected": selected,
        "environments": len(chosen),
        "arms": summaries,
        "comparisons": comparisons,
        "primary_lower95": lower_bound(primary),
    }
