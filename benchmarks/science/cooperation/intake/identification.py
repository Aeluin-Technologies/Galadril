"""Exact binary counterexamples for hidden selection and missing target outcomes."""

from dataclasses import dataclass
from fractions import Fraction
from itertools import product


@dataclass(frozen=True)
class Model:
    """Joint observational cell probabilities and target interventional contrast."""

    observed: tuple[Fraction, ...]
    effect: Fraction


def _selection(success: tuple[int, int, int, int]) -> Model:
    """Use a fair hidden cause, treatment propensities 1/4 and 3/4, binary Y."""
    cells = [Fraction(0) for _ in range(4)]
    effects = [Fraction(0), Fraction(0)]
    for hidden, treatment in product(range(2), repeat=2):
        assigned = Fraction(3 if treatment == hidden else 1, 4)
        positive = Fraction(success[2 * treatment + hidden], 16)
        effects[treatment] += positive / 2
        cells[2 * treatment] += assigned * (1 - positive) / 2
        cells[2 * treatment + 1] += assigned * positive / 2
    return Model(tuple(cells), effects[1] - effects[0])


def _transport(treated: Fraction) -> Model:
    """The source is randomized and fully observed, the target exposes T only."""
    # The source records all four equiprobable (T,Y) cells. Cross them
    # independently with the target treatment, marginalizing out target Y.
    cells = [Fraction(0) for _ in range(8)]
    rates = (Fraction(1, 2), treated)
    for source, treatment in product(range(4), range(2)):
        for mass in (rates[treatment], 1 - rates[treatment]):
            cells[2 * source + treatment] += mass / 8
    return Model(tuple(cells), rates[1] - rates[0])


def challenges() -> tuple[tuple[Model, Model], tuple[Model, Model]]:
    """Construct two pairs with equal observations and different target effects.

    Each binary draw uses an independent uniform exogenous disturbance.
    The second challenge assumes no cross-population invariance.
    """
    return (
        (_selection((4, 12, 4, 12)), _selection((5, 9, 7, 11))),
        (_transport(Fraction(1, 2)), _transport(Fraction(3, 4))),
    )
