"""Freeze every legal one-bit posterior from the common anonymous panel."""

import json
import sys
from dataclasses import dataclass
from fractions import Fraction
from hashlib import sha256
from pathlib import Path

from amarth.knowledge.acquisition import Offer, Problem, evaluate
from pydantic import TypeAdapter

from science.causrca_eval.checks import Rivals
from science.causrca_eval.open_cases import Trial

type Distribution = tuple[Fraction, ...]
type Branches = dict[str, tuple[Distribution, Distribution]]
COST = Fraction(1, 100)
ACCURACY = Fraction(4, 5)
OPEN_SHA256 = "8ebb757cfb57734d9243496c2098d37edebae423898f552e6fd7847c284e15e0"


@dataclass(frozen=True)
class Table:
    """The last class is OTHER. Branch zero is negative, one positive."""

    rivals: Rivals
    prior: Distribution
    challenge: str | None
    active: str | None
    branches: Branches
    expected_net: Fraction


def plan(rivals: Rivals, challenge: str | None) -> Table:
    """Solve the common design, retaining forced branches for every control."""
    channels = sorted({c for rival in rivals for c in rival})
    if (
        len(set(rivals)) != len(rivals)
        or any(not r or tuple(sorted(set(r))) != r for r in rivals)
        or (challenge not in channels if channels else challenge is not None)
    ):
        raise ValueError("Invalid binary inspection family")
    n = len(rivals) + 1
    prior = (Fraction(1, n),) * n
    if not channels:
        return Table(rivals, prior, None, None, {}, Fraction())
    keys = {f"q{i:03}": channel for i, channel in enumerate(channels)}
    offers = tuple(
        Offer(
            key=key,
            lineage=(f"source{key[1:]}",),
            cost=COST,
            positive=tuple(
                ACCURACY if channel in r else 1 - ACCURACY for r in rivals
            )
            + (Fraction(1, 2),),
        )
        for key, channel in keys.items()
    )
    problem = Problem(
        prior=prior,
        targets=tuple(range(n)),
        offers=offers,
        budget=COST,
        origins=("raw",),
    )
    decision = evaluate(problem)
    if decision.probabilities != prior:
        raise ValueError("Changed prior")
    chosen = keys[decision.next_key] if decision.next_key is not None else None
    branches: Branches = {}
    for key, channel in keys.items():
        negative = evaluate(problem, ((key, False),))
        positive = evaluate(problem, ((key, True),))
        if negative.next_key is not None or positive.next_key is not None:
            raise ValueError("Inspection exceeded the one-bit budget")
        branches[channel] = negative.probabilities, positive.probabilities
    return Table(rivals, prior, challenge, chosen, branches, decision.net)


def encode(trial: Trial, table: Table) -> bytes:
    """Commit to exact rational distributions and both raw-input identities."""
    payload = {
        "prefix": trial.expanded.prefix_sha256,
        "graph": trial.expanded.graph_sha256,
        "sets": table.rivals,
        "prior": table.prior,
        "challenge": table.challenge,
        "active": table.active,
        "expected_net": table.expected_net,
        "cost": COST,
        "accuracy": ACCURACY,
        "branches": table.branches,
    }
    return (json.dumps(payload, sort_keys=True, default=str) + "\n").encode()


def main() -> None:
    """Read the fixed anonymous panel in the networkless planning action."""
    if Path("../pilot/replay/machine.zip").exists():
        raise ValueError("Archive visible while selecting questions")
    raw = Path("open_cases.jsonl").read_bytes()
    if sha256(raw).hexdigest() != OPEN_SHA256:
        raise ValueError("Unregistered inspection stream")
    decoder = TypeAdapter(Trial)
    for line in raw.splitlines():
        trial = decoder.validate_json(line)
        sys.stdout.buffer.write(
            encode(trial, plan(trial.expanded.rivals, trial.question))
        )


if __name__ == "__main__":
    main()
