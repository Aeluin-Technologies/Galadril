"""Adversarial same-law challenge with no mechanism vote or promotion."""

import json
from hashlib import sha256
from random import Random

from allocation import PROTOCOL, static
from amarth.discovery.constraint import Rows, StaticDesign, fit_static
from amarth.planning.portfolio.selection import (
    Goal,
    Mission,
    Portfolio,
    review_methods,
)


def _sample(seed: int) -> Rows:
    rng = Random(seed)
    rows: list[tuple[float, ...]] = []
    for _ in range(512):
        u = rng.gauss()
        rows.append((u + rng.gauss(), u + rng.gauss(), rng.gauss()))
    return tuple(rows)


def _choice(rows: Rows, sufficient: bool) -> Portfolio:
    mission = Mission(
        profile="discovery_portfolio_v1",
        protocol_sha256=PROTOCOL,
        projection_sha256=sha256(
            json.dumps(rows, allow_nan=False).encode()
        ).hexdigest(),
        design=static(sufficient),
        samples=len(rows),
        goals=(
            Goal(evidence="cpdag", value=1),
            Goal(evidence="pag", value=1),
            Goal(evidence="bic", value=1),
            Goal(evidence="separators", value=1),
        ),
        prices=(("pc", 1), ("fci", 1), ("ges", 1)),
        available=3,
        max_calls=3,
    )
    option = review_methods(mission, mission.digest()).selected
    expected = ("fci", "ges", "pc") if sufficient else ("fci",)
    if (
        option is None
        or option.methods != expected
        or option.cost != len(expected)
    ):
        raise AssertionError("Incompatible static method selection")
    return option


def check_votes() -> int:
    """Report all native X,Y marks. Unanimity cannot select a mechanism."""
    archive: dict[int, dict[str, tuple[int, int]]] = {}
    unanimous = 0
    for seed in range(9300, 9312):
        rows = _sample(seed)
        _choice(rows, False)
        marks: dict[str, tuple[int, int]] = {}
        for design in _choice(rows, True).designs:
            if not isinstance(design, StaticDesign):
                raise AssertionError("Mixed scientific profiles")
            matrix = fit_static(rows, design).matrix
            marks[design.method] = (matrix[0][1], matrix[1][0])
        archive[seed] = marks
        unanimous += int(all(a != 0 and b != 0 for a, b in marks.values()))
    print("portfolio.votes", unanimous, json.dumps(archive, sort_keys=True))
    return len(archive)
