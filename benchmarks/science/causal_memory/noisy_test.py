"""Audit policy trees against a direct probability and risk enumeration."""

import unittest
from fractions import Fraction
from functools import cache
from hashlib import sha256
from itertools import combinations, product
from math import prod

from science.causal_memory.noisy import frame
from science.evidence import publish

type _History = tuple[tuple[int, bool], ...]
_EDGES = ("xy", "xz", "zy", "xw", "wy", "zw", "wz")
_COST = Fraction(1, 100)


def _reachable(world: int) -> bool:
    """Close the observed edge relation without enumerating simple paths."""
    reached = {"x"}
    while True:
        new = {
            v
            for i, (u, v) in enumerate(_EDGES)
            if u in reached and world & (1 << i)
        }
        if new <= reached:
            return "y" in reached
        reached.update(new)


@cache
def _joint(mask: int, history: _History) -> tuple[Fraction, Fraction]:
    """Sum prior times likelihood separately by target for this transcript."""
    yes = no = 0
    for world in range(128):
        mass = 1
        for bit in range(7):
            mass *= 4 if (mask ^ world) & (1 << bit) == 0 else 1
        for index, positive in history:
            mass *= 4 if bool(world & (1 << index)) == positive else 1
        if _reachable(world):
            yes += mass
        else:
            no += mass
    scale = prod((5,) * (7 + len(history)))
    return Fraction(no, scale), Fraction(yes, scale)


def _posterior(mask: int, history: _History) -> Fraction:
    absent, present = _joint(mask, history)
    return present / (absent + present)


def _loss(mask: int, history: _History, actions: tuple[int, ...]) -> Fraction:
    """Integrate both squared errors against each answer and target event."""
    risk = Fraction(0)
    for replies in product((False, True), repeat=len(actions)):
        branch = history + tuple(zip(actions, replies, strict=True))
        absent, present = _joint(mask, branch)
        p = _posterior(mask, branch)
        risk += absent * 2 * p**2 + present * 2 * (1 - p) ** 2
    no, yes = _joint(mask, history)
    return risk / (no + yes) + len(actions) * _COST


def _best(mask: int, history: _History, limit: int) -> tuple[int, ...]:
    remaining = sorted(set(range(7)) - {key for key, _ in history})
    return min(
        (_loss(mask, history, subset), size, subset)
        for size in range(limit + 1)
        for subset in combinations(remaining, size)
    )[2]


def _check_tree(mask: int, fixed: bool) -> list[str]:
    best = _best(mask, (), 2 if fixed else 1)
    first = best[0] if best else -1
    actions = [str(first)]
    posterior: list[str] = []
    for positive in (False, True):
        history: _History = ((first, positive),) if best else ()
        follow = best[1:] if fixed or not best else _best(mask, history, 1)
        actions.append(str(follow[0] if follow else -1))
        for answer in (False, True):
            branch = history + (((follow[0], answer),) if follow else ())
            posterior.append(str(_posterior(mask, branch)))
    return actions + posterior


class FrameTest(unittest.TestCase):
    def test_policies_and_all_counterfactual_replies(self) -> None:
        """Cover sparse, dense, cyclic and asymmetric proposals without truth."""
        digest = sha256()
        for mask in range(128):
            with self.subTest(mask=mask):
                expected = [
                    str(mask),
                    str(_posterior(mask, ())),
                    *_check_tree(mask, False),
                    *_check_tree(mask, True),
                ]
                line = "\t".join(expected)
                self.assertEqual(frame(mask), line)
                digest.update((line + "\n").encode("ascii"))
        publish("oracle.sha256", (digest.hexdigest() + "\n").encode("ascii"))

    def test_reject_out_of_range_bits_and_boolean_masks(self) -> None:
        for mask in (-1, 128, True, False):
            with self.subTest(mask=mask), self.assertRaises(ValueError):
                frame(mask)


if __name__ == "__main__":
    unittest.main()
