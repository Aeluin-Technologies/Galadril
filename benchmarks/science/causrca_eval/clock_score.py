"""Private, paired scoring of the pre-alarm support intervention."""

from collections import Counter
from fractions import Fraction

from science.causrca_eval.clock_view import Pair
from science.causrca_eval.triage_replay import Outcome, Summary, report
from science.causrca_eval.triage_score import Ranking


def support_counts(
    pairs: tuple[Pair, ...], labels: tuple[Ranking, ...]
) -> dict[str, int]:
    """Partition missing manipulated channels and count the extra rivals."""
    counts: Counter[str] = Counter(
        triggered=0,
        moved_old=0,
        masked=0,
        extra_non_target=0,
        tied=0,
        later=0,
        no_prior=0,
        alarm=0,
        unseen=0,
        missing=0,
    )
    for pair, actual in zip(pairs, labels, strict=True):
        support = pair.support
        extra = support.masked
        counts["triggered"] += bool(extra)
        counts["moved_old"] += pair.second != pair.stable
        counts["masked"] += len(extra)
        counts["extra_non_target"] += len(extra.difference(actual))
        missing = frozenset(actual).difference(support.initial)
        counts["missing"] += len(missing)
        counts["tied"] += len(missing & support.tied)
        counts["later"] += len(missing & support.later)
        counts["no_prior"] += len(missing & support.no_prior)
        counts["alarm"] += len(missing & support.alarms)
        counts["unseen"] += len(
            missing - extra - support.no_prior - support.alarms
        )
    return dict(counts)


def contrast(
    labels: tuple[Ranking, ...],
    baseline: tuple[Ranking, ...],
    revised: tuple[Ranking, ...],
) -> Summary:
    """Compare two complete arms, distinguishing new answers from corrections."""
    rows = tuple(
        Outcome(y, a, b, None)
        for y, a, b in zip(labels, baseline, revised, strict=True)
    )
    if not rows:
        raise ValueError("Empty evaluation group")
    result = report(rows, (Fraction(1),) * len(rows))
    return {
        key: result[key]
        for key in (
            "map3",
            "top1",
            "all3",
            "coverage",
            "corrected",
            "regressed",
        )
    } | dict(
        complete_support=str(
            sum(set(row.actual).issubset(row.advised) for row in rows)
        ),
        candidates=str(sum(map(len, revised))),
        ap_up=str(sum(row.gain > 0 for row in rows)),
        ap_down=str(sum(row.gain < 0 for row in rows)),
        joint_up=str(
            sum(
                set(r.actual).issubset(r.advised[:3])
                and not set(r.actual).issubset(r.initial[:3])
                for r in rows
            )
        ),
        joint_down=str(
            sum(
                set(r.actual).issubset(r.initial[:3])
                and not set(r.actual).issubset(r.advised[:3])
                for r in rows
            )
        ),
    )
