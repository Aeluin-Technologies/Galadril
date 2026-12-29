"""Adversarial same-law challenge with no mechanism vote or promotion."""

import json
from hashlib import sha256
from random import Random

from allocation import PROTOCOL, static
from amarth.discovery.constraint import (
    Rows,
    Static,
    StaticDesign,
    fit_static,
    read_endpoints,
)
from amarth.planning.portfolio.selection import (
    Goal,
    Mission,
    Profile,
    review_methods,
)


def _methods(sufficient: bool) -> tuple[str, ...]:
    return ("fci", "ges", "pc") if sufficient else ("fci",)


def _sample(seed: int) -> Rows:
    rng = Random(seed)
    rows: list[tuple[float, ...]] = []
    for _ in range(512):
        u = rng.gauss()
        rows.append((u + rng.gauss(), u + rng.gauss(), rng.gauss()))
    return tuple(rows)


def checked_designs(
    designs: tuple[Profile, ...], sufficient: bool
) -> tuple[StaticDesign, ...]:
    """Require the complete ordered roster with unchanged study assumptions."""
    names = _methods(sufficient)
    if len(designs) != len(names):
        raise AssertionError("Incomplete static roster")
    reference = static(sufficient)
    checked: list[StaticDesign] = []
    for name, design in zip(names, designs, strict=True):
        expected = reference.model_copy(update={"method": name})
        if not isinstance(design, StaticDesign) or design != expected:
            raise AssertionError("Unexpected static provider or study design")
        checked.append(design)
    return tuple(checked)


def checked_marks(outputs: tuple[Static, ...]) -> dict[str, tuple[int, int]]:
    """Validate all three distinct provider results before comparing marks."""
    designs = checked_designs(tuple(output.design for output in outputs), True)
    marks: dict[str, tuple[int, int]] = {}
    for design, output in zip(designs, outputs, strict=True):
        matrix = read_endpoints(
            [list(row) for row in output.matrix],
            len(design.columns),
            circles=design.method == "fci",
        )
        marks[design.method] = (matrix[0][1], matrix[1][0])
    return marks


def _choice(rows: Rows, sufficient: bool) -> tuple[StaticDesign, ...]:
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
    expected = _methods(sufficient)
    if (
        option is None
        or option.methods != expected
        or option.cost != len(expected)
    ):
        raise AssertionError("Incompatible static method selection")
    return checked_designs(option.designs, sufficient)


def check_votes() -> int:
    """Report all native X,Y marks. Unanimity cannot select a mechanism."""
    archive: dict[int, dict[str, tuple[int, int]]] = {}
    unanimous = 0
    for seed in range(9300, 9312):
        rows = _sample(seed)
        _choice(rows, False)
        designs = _choice(rows, True)
        marks = checked_marks(
            tuple(fit_static(rows, design) for design in designs)
        )
        archive[seed] = marks
        unanimous += int(all(a != 0 and b != 0 for a, b in marks.values()))
    print("portfolio.votes", unanimous, json.dumps(archive, sort_keys=True))
    return len(archive)
