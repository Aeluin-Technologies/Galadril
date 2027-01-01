"""Audit one assumption of the frozen causRCA table without reading outcomes."""

import json
from collections import Counter
from fractions import Fraction
from hashlib import sha256
from pathlib import Path

from amarth.knowledge.acquisition import Distribution, Offer, Problem, evaluate
from amarth.knowledge.sensitivity import Gain, Sensitivity, assess
from pydantic import BaseModel, ConfigDict

from science.causrca_eval.active import ACCURACY, COST, Table
from science.evidence import publish

_PIN = "91aebdcdfcab9810c48581e6953db464a5bccbed682692f7dabbe5bfb7e70a2d"
type Group = tuple[int, int]


class _Plan(BaseModel):
    """Only decode the pinned planning payload, never a private grade."""

    model_config = ConfigDict(
        frozen=True, strict=True, extra="forbid", hide_input_in_errors=True
    )
    prefix: str
    graph: str
    sets: tuple[tuple[str, ...], ...]
    prior: tuple[str, ...]
    challenge: str | None
    active: str | None
    expected_net: str
    cost: str
    accuracy: str
    branches: dict[str, tuple[tuple[str, ...], tuple[str, ...]]]

    def decode(self) -> Table:
        if Fraction(self.cost) != COST or Fraction(self.accuracy) != ACCURACY:
            raise ValueError("Mismatched acquisition model")
        return Table(
            self.sets,
            tuple(map(Fraction, self.prior)),
            self.challenge,
            self.active,
            {
                key: (tuple(map(Fraction, no)), tuple(map(Fraction, yes)))
                for key, (no, yes) in self.branches.items()
            },
            Fraction(self.expected_net),
        )


def inspect_plan(table: Table) -> Sensitivity | None:
    """Bind the nominal responses and vary only the unknown membership mix.

    Raises:
        ValueError: A choice or posterior does not match the nominal experiment.
    """
    channel = table.active
    if channel is None:
        if (
            table.rivals
            or table.expected_net
            or table.branches
            or table.prior != (Fraction(1),)
        ):
            raise ValueError("Invalid stopped plan")
        return None
    n = len(table.rivals)
    if (
        not n
        or table.prior != (Fraction(1, n + 1),) * (n + 1)
        or channel not in table.branches
    ):
        raise ValueError("Invalid active question")
    rates: Distribution = tuple(
        ACCURACY if channel in rival else 1 - ACCURACY for rival in table.rivals
    )
    offer = Offer("reading", ("inspector",), COST, (*rates, Fraction(1, 2)))
    model = Problem(
        table.prior, tuple(range(n + 1)), (offer,), COST, ("prefix", "graph")
    )
    for positive, expected in zip(
        (False, True), table.branches[channel], strict=True
    ):
        if evaluate(model, ((offer.key, positive),)).probabilities != expected:
            raise ValueError("Unbound posterior")
    result = assess(
        model, (*rates, 1 - ACCURACY), (*rates, ACCURACY), outside=n
    )
    if result is None or result.brier_net.nominal != table.expected_net:
        raise ValueError("Nominal decision changed")
    return result


def _metrics(value: Gain) -> dict[str, str | None]:
    return {
        "nominal": str(value.nominal),
        "minimum": str(value.minimum),
        "maximum": str(value.maximum),
        "worst_world": str(value.worst_world),
        "epsilon": None if value.epsilon is None else str(value.epsilon),
    }


def audit(raw: bytes) -> bytes:
    """Require the exact planning release and emit only strata, never channels."""
    if sha256(raw).hexdigest() != _PIN or len(raw.splitlines()) != 14:
        raise ValueError("Unregistered planning stream")
    counts: Counter[Group] = Counter()
    values: dict[Group, Sensitivity] = {}
    empty = 0
    for line in raw.splitlines():
        table = _Plan.model_validate_json(line).decode()
        result = inspect_plan(table)
        if result is None:
            empty += 1
            continue
        key = (
            len(table.rivals),
            sum(table.active in rival for rival in table.rivals),
        )
        if values.setdefault(key, result) != result:
            raise ArithmeticError("Inconsistent family bounds")
        counts[key] += 1
    cells = [
        dict(
            n=n,
            k=k,
            count=count,
            brier_net=_metrics(values[n, k].brier_net),
            decision=_metrics(values[n, k].decision),
        )
        for (n, k), count in sorted(counts.items())
    ]
    return json.dumps(
        dict(families=empty + counts.total(), empty=empty, groups=cells),
        sort_keys=True,
    ).encode("ascii")


def main() -> None:
    """Accept no runtime paths and require the isolated planning mount."""
    root = Path("benchmarks/science")
    if (root / "pilot/replay/machine.zip").exists():
        raise ValueError("Archive exposed to audit")
    path = root / "causrca_eval/active.jsonl"
    if path.stat().st_size > 65536:
        raise ValueError("Excessive planning artifact")
    publish("robustness.json", audit(path.read_bytes()))


if __name__ == "__main__":
    main()
