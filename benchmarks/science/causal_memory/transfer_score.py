"""Offline reader of authenticated role outputs. Call each phase separately.

The coordinator verifies digests and signatures and enforces opening order.
This pure reader has no file access and never receives the public archive.
"""

from collections import Counter
from dataclasses import dataclass
from fractions import Fraction
from random import Random

type Table = list[list[str]]
type Estimate = dict[str, int | float | list[float] | None]
type Decisions = tuple[tuple[Fraction, int], ...]
_HALF = Fraction(1, 2)
_VIEWS = ("lag", "flow")
_ARMS = ("prior", "always", "nominal", "guard")


@dataclass(frozen=True, slots=True)
class Report:
    """Aggregate paired outcomes. No individual forecasts or labels."""

    primary: Estimate
    arms: dict[str, Estimate]
    complete: dict[str, Estimate]
    controls: dict[str, dict[str, int]]
    counts: dict[str, int]


def _rows(data: bytes, width: int, *, indexed: bool = True) -> Table:
    lines = [line.split("\t") for line in data.decode("ascii").splitlines()]
    if any(
        len(row) != width or (indexed and row[0] != str(i))
        for i, row in enumerate(lines)
    ):
        raise ValueError("Invalid or reordered ledger")
    return lines


def _bit(text: str) -> int:
    if text not in ("0", "1"):
        raise ValueError("Invalid bit")
    return int(text)


def _rate(text: str) -> Fraction:
    value = Fraction(text)
    if not 0 <= value <= 1 or str(value) != text:
        raise ValueError("Invalid probability")
    return value


def _table(data: bytes) -> dict[tuple[str, str], list[str]]:
    rows = _rows(data, 14, indexed=False)
    by_key = {(r[0], r[1]): r for r in rows}
    keys = {
        ("lag", "unique"),
        ("lag", "open"),
        ("flow", "same"),
        ("flow", "opposite"),
        ("flow", "open"),
    }
    if set(by_key) != keys or len(rows) != len(keys):
        raise ValueError("Incomplete policy table")
    for row in rows:
        if _bit(row[13]) > _bit(row[12]):
            raise ValueError("Unexpected guard purchase")
        for value in row[2:12]:
            _ = _rate(value)
    return by_key


def _orient(row: list[str], proposal: int) -> list[str]:
    p, no, yes = map(_rate, (row[2], row[10], row[11]))
    # Store P(direction=1) on stop, older order zero, older order one.
    rates = (p, no, yes) if proposal else (1 - p, 1 - yes, 1 - no)
    return [*map(str, rates), *row[12:]]


def plan(policies: bytes, current: bytes) -> bytes:
    """Freeze both responses for every proposal before opening any history."""
    table = _table(policies)
    result: list[str] = []
    for i, x, m, status, duration in _rows(current, 5):
        c, lag = int(x), int(m)
        if (
            c not in (-1, 0, 1)
            or lag not in (-2, -1, 0, 1)
            or int(duration) < 0
        ):
            raise ValueError("Invalid current measurement")
        if lag == -2:
            valid = (
                ("provider_error",)
                if c >= 0
                else ("missing", "tie_provider_error")
            )
        else:
            valid = ("ok",) if c >= 0 else ("tie",)
        if status not in valid:
            raise ValueError("Inconsistent current status")
        fields = [i, x, m]
        if c < 0 or lag == -2:
            fields.extend((["1/2"] * 3 + ["0", "0"]) * 2)
        else:
            key = "open" if lag < 0 else "unique"
            order = "open" if lag < 0 else "same" if c == lag else "opposite"
            fields.extend(_orient(table["lag", key], 1 if lag < 0 else lag))
            fields.extend(_orient(table["flow", order], c))
        result.append("\t".join(fields) + "\n")
    return "".join(result).encode("ascii")


def predict(plans: bytes, history: bytes) -> bytes:
    """Charge every committed attempt. A nonanswer preserves the prior."""
    output: list[str] = []
    for row, answer in zip(_rows(plans, 13), _rows(history, 6), strict=True):
        i, sign, status, duration, flat, journal = answer
        h = int(sign)
        if min(int(duration), int(flat), int(journal)) < 0 or h not in (
            -1,
            0,
            1,
        ):
            raise ValueError("Invalid historical measurement")
        if status not in (("tie", "missing") if h == -1 else ("ok",)):
            raise ValueError("Inconsistent historical status")
        fields = [i, row[1], row[2], sign]
        usable = int(row[1]) >= 0 and int(row[2]) != -2
        for offset in (3, 8):
            stop, zero, one, nominal, guard = row[offset : offset + 5]
            reply = (zero, one)[h] if h >= 0 else stop
            for buy in (0, int(usable), _bit(nominal), _bit(guard)):
                fields.extend((reply if buy else stop, str(buy)))
        output.append("\t".join(fields) + "\n")
    return "".join(output).encode("ascii")


@dataclass(frozen=True, slots=True, repr=False)
class _Case:
    block: int
    truth: int
    signals: tuple[int, int, int]
    decisions: Decisions

    def state(self, arm: int) -> int:
        p = self.decisions[arm][0]
        if p == _HALF:
            return 1
        return 2 * int((p > _HALF) == self.truth)


def _read(terminal: bytes, reference: bytes) -> list[_Case]:
    cases: list[_Case] = []
    for row, ref in zip(_rows(terminal, 20), _rows(reference, 3), strict=True):
        choices = tuple(
            (_rate(row[k]), _bit(row[k + 1])) for k in range(4, 20, 2)
        )
        cases.append(
            _Case(
                int(ref[1]),
                _bit(ref[2]),
                (int(row[1]), int(row[2]), int(row[3])),
                choices,
            )
        )
    groups = {c.block for c in cases}
    if groups != set(range(len(groups))):
        raise ValueError("Invalid reference components")
    return cases


def _metrics(cases: list[_Case], arm: int) -> Estimate:
    n = len(cases)
    tally: Counter[tuple[int, int]] = Counter()
    brier = Fraction()
    bins = [Fraction()] * 10
    attempts = missing = 0
    for case in cases:
        p, paid = case.decisions[arm]
        tally[case.state(arm - arm % 4), case.state(arm)] += 1
        attempts += paid
        missing += paid * int(case.signals[2] == -1)
        brier += 2 * (p - case.truth) ** 2
        bins[min(9, int(10 * p))] += p - case.truth
    error, abstain, correct = (
        sum(tally[i, j] for i in range(3)) for j in range(3)
    )
    return dict(
        correct=correct,
        error=error,
        abstain=abstain,
        purchases=attempts,
        paid_without_bit=missing,
        corrections=tally[0, 2],
        regressions=tally[2, 0],
        lost_correct=tally[2, 1],
        lost_error=tally[0, 1],
        new_correct=tally[1, 2],
        new_error=tally[1, 0],
        coverage=(n - abstain) / n if n else None,
        decision_loss=(error + abstain / 2) / n if n else None,
        brier=float(brier / n) if n else None,
        priced_brier=float((brier + Fraction(attempts, 100)) / n)
        if n
        else None,
        ece=float(sum(map(abs, bins)) / n) if n else None,
    )


def _paired(cases: list[_Case]) -> Estimate:
    sizes = Counter(c.block for c in cases)
    gains: Counter[int] = Counter()
    for c in cases:
        gains[c.block] += c.state(7) - c.state(4)
    total = gains.total()
    n, b = len(cases), len(sizes)
    leave = [
        (total - gains[k]) / (2 * (n - size))
        for k, size in sizes.items()
        if size < n
    ]
    samples: list[float] = []
    if n:
        rng = Random(20270101)
        for _ in range(10_000):
            draw = [rng.randrange(b) for _ in range(b)]
            samples.append(
                sum(gains[k] for k in draw) / (2 * sum(sizes[k] for k in draw))
            )
        samples.sort()
    return dict(
        blocks=b,
        informative=sum(bool(g) for g in gains.values()),
        gain=total / (2 * n) if n else None,
        interval=[samples[249], samples[9749]] if samples else None,
        delete_one=[min(leave), max(leave)] if leave else None,
    )


def _arms(cases: list[_Case]) -> dict[str, Estimate]:
    return {
        f"{v}-{a}": _metrics(cases, 4 * i + j)
        for i, v in enumerate(_VIEWS)
        for j, a in enumerate(_ARMS)
    }


def score(
    plans: bytes, terminal: bytes, history: bytes, reference: bytes
) -> Report:
    """Verify binding and alignment before computing any performance figure."""
    if terminal != predict(plans, history):
        raise ValueError("Terminal forecasts do not match commitments")
    cases = _read(terminal, reference)
    complete = [
        c
        for c in cases
        if c.signals[0] >= 0 and c.signals[1] != -2 and c.signals[2] >= 0
    ]
    controls: dict[str, dict[str, int]] = {}
    for j, key in enumerate(("current", "pcmci", "old")):
        correct = sum(c.signals[j] == c.truth for c in cases)
        abstain = sum(c.signals[j] < 0 for c in cases)
        controls[key] = dict(
            correct=correct,
            error=len(cases) - correct - abstain,
            abstain=abstain,
        )
    counts = dict(
        pairs=len(cases),
        complete=len(complete),
        truth_one=sum(c.truth for c in cases),
    )
    return Report(
        _paired(cases), _arms(cases), _arms(complete), controls, counts
    )
