"""Private training projections and fixed-denominator timed diagnosis measures."""

from collections.abc import Iterable
from decimal import Decimal
from statistics import fmean

from science.causrca import Recording, alias
from science.causrca.channels import CHANNELS
from science.causrca.reader import recording, seconds
from science.causrca_eval import score
from science.contracts import Observation
from science.metrics import ranking

_NUMERIC = {
    alias(name)
    for name, kind in CHANNELS.items()
    if kind in {"Continuous", "Counter"}
}
type Envelope = frozenset[str] | tuple[Decimal, Decimal]
type Reference = dict[str, list[Envelope]]
type Ranking = tuple[str, ...]
type Scored = tuple[Recording, Ranking, Ranking]


def _events(
    rows: Iterable[Observation], cutoff: Decimal | None = None
) -> Iterable[tuple[str, str, Decimal]]:
    previous = Decimal(0)
    for index, row in enumerate(rows):
        instant = seconds(row.timestamp)
        if (
            row.index != index
            or instant < previous
            or (cutoff is not None and instant > cutoff)
        ):
            raise ValueError("Invalid diagnosis prefix")
        ((key, cell),) = ((k, v) for k, v in row.values if v)
        yield key, cell, instant
        previous = instant


def train(
    cases: Iterable[tuple[Recording, Iterable[Observation]]],
) -> Reference:
    """One vote per observed ordinary training log, independent of event frequency."""
    seen: set[str] = set()
    result: Reference = {}
    for case, rows in cases:
        if (
            case != recording(case.selection)
            or case.split != "train"
            or case.run
            or case.selection in seen
        ):
            raise ValueError("Invalid ordinary reference member")
        seen.add(case.selection)
        states: dict[str, set[str]] = {}
        for key, value, _ in _events(rows):
            states.setdefault(key, set()).add(value)
        for key, values in states.items():
            support = result.setdefault(key, [])
            if key in _NUMERIC:
                numbers = tuple(map(Decimal, values))
                support.append((min(numbers), max(numbers)))
            else:
                support.append(frozenset(values))
    if not result:
        raise ValueError("No reference observations")
    return result


def _contains(envelope: Envelope, value: str) -> bool:
    if isinstance(envelope, frozenset):
        return value in envelope
    lower, upper = envelope
    return lower <= Decimal(value) <= upper


def projection(
    reference: Reference, rows: Iterable[Observation], cutoff: Decimal
) -> bytes:
    """Project terminal observations only. Do not supply scenario IDs or names."""
    latest = {key: (value, t) for key, value, t in _events(rows, cutoff)}
    payload = bytearray()
    for key, (value, t) in sorted(latest.items()):
        panel = reference.get(key, [])
        covered = sum(_contains(envelope, value) for envelope in panel)
        payload.extend(
            f"{int(key[1:]) + 1} {covered} {len(panel)} {int(t * 1000)}\n".encode(
                "ascii"
            )
        )
    return bytes(payload)


def metrics(
    cases: tuple[tuple[Ranking, Ranking], ...],
) -> dict[str, float | None]:
    """Report upstream conventions and any-root accuracy without dropping misses."""
    abstentions = sum(not prediction for _, prediction in cases)
    runs = len(cases)
    if not runs:
        raise ValueError("Missing cohort")
    output: dict[str, float | None] = {
        "runs": runs,
        "abstentions": abstentions,
        "answered": runs - abstentions,
    }
    for k in (1, 3, 5):
        values = [score(truth, pred, k) for truth, pred in cases]
        answered = [v.ap for v in values if v.ap is not None]
        output[f"Prec@{k}"] = sum(v.hit for v in values) / runs
        output[f"MAP@{k}"] = fmean(answered) if answered else None
        if k < 5:
            output[f"Accuracy@{k}"] = fmean(
                ranking(truth, pred, k).hit for truth, pred in cases
            )
    return output


def calibrate(cases: tuple[Scored, ...]) -> float:
    """Estimate top-one correctness among answers using validation logs only."""
    seen: set[str] = set()
    hits: list[bool] = []
    for case, truth, pred in cases:
        if (
            case != recording(case.selection)
            or case.split != "validation"
            or not case.run
            or case.selection in seen
        ):
            raise ValueError("Invalid calibration split")
        seen.add(case.selection)
        if pred:
            hits.append(ranking(truth, pred, 1).hit)
    if not hits:
        raise ValueError("No calibration answers")
    return (sum(hits) + 0.5) / (len(hits) + 1)
