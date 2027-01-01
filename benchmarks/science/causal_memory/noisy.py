"""Freeze two noisy local-path policies before revealing any graph labels.

Each binary proposal defines an assumed product law on all seven arcs.
Agreement probabilities and answer noise are stipulated, not calibrated.
The target is reachability in this local directed graph only.
"""

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from fractions import Fraction
from itertools import combinations, product

from amarth.knowledge.acquisition import Offer, Problem, Review, evaluate
from amarth.knowledge.pair import immediate, plan

_KEYS = tuple(f"q{i}" for i in range(7))
_WORLDS = range(128)
_COST = Fraction(1, 100)
_POSITIVE = Fraction(4, 5)
_NEGATIVE = Fraction(1, 5)
# Direct edge, the two two-hop paths, and both orders of the intermediates.
_PATHS = (1, 6, 24, 50, 76)
_TARGETS = tuple(
    int(any(world & path == path for path in _PATHS)) for world in _WORLDS
)
type _Actions = tuple[int, ...]
type _History = tuple[tuple[str, bool], ...]
type _Mass = tuple[int, int]


def _offer(i: int) -> Offer:
    return Offer(
        key=_KEYS[i],
        lineage=(f"source{i}",),
        cost=_COST,
        positive=tuple(
            _POSITIVE if world & (1 << i) else _NEGATIVE for world in _WORLDS
        ),
    )


_OFFERS = tuple(_offer(i) for i in range(7))


def _branches(weights: tuple[int, ...], actions: _Actions) -> Iterator[_Mass]:
    """Group worlds by queried bits before applying the binary noise channel.

    Return absent and present joint masses in lexicographic answer order.
    Their common denominator is 5 raised to seven plus the question count.
    """
    bits = tuple(1 << i for i in actions)
    support = sum(bits)
    totals: dict[int, list[int]] = {}
    for world, mass in enumerate(weights):
        totals.setdefault(world & support, [0, 0])[_TARGETS[world]] += mass
    for answers in product((False, True), repeat=len(bits)):
        reply = sum(bit for bit, yes in zip(bits, answers, strict=True) if yes)
        absent = present = 0
        for pattern, (no, yes) in totals.items():
            agreements = len(bits) - (pattern ^ reply).bit_count()
            likelihood = 1 << (2 * agreements)
            absent += likelihood * no
            present += likelihood * yes
        yield absent, present


def _risk(
    weights: tuple[int, ...], actions: _Actions, penalty: Fraction | None
) -> Fraction:
    """Integrate the selected Bayes risk and fixed acquisition cost."""
    loss = Fraction(0)
    for absent, present in _branches(weights, actions):
        if penalty is None:
            loss += Fraction(2 * absent * present, absent + present)
        else:
            loss += min(
                Fraction(absent),
                Fraction(present),
                penalty * (absent + present),
            )
    return loss / (5**7, 5**8, 5**9)[len(actions)] + len(actions) * _COST


def _fixed(
    weights: tuple[int, ...], penalty: Fraction | None = None
) -> _Actions:
    """Optimize all 29 fixed sets, preferring shorter then earlier queries."""
    candidates = (
        (_risk(weights, subset, penalty), size, subset)
        for size in range(3)
        for subset in combinations(range(7), size)
    )
    return min(candidates)[2]


@dataclass(frozen=True, slots=True)
class _Step:
    probability: Fraction
    action: int


def _reviewer(
    problem: Problem, select: Callable[[Problem, _History], Review] = evaluate
) -> Callable[[_History], _Step]:
    """Share only exact ordered transcripts within this one proposal."""
    decisions: dict[_History, _Step] = {}

    def read(history: _History) -> _Step:
        if history not in decisions:
            result = select(problem, history)
            key = result.next_key
            decisions[history] = _Step(
                probability=result.probabilities[1],
                action=-1 if key is None else _KEYS.index(key),
            )
        return decisions[history]

    return read


def _tree(
    read: Callable[[_History], _Step], fixed: _Actions | None
) -> tuple[str, ...]:
    """Encode all four answer branches, repeating stopped posteriors."""
    if fixed is None:
        first = read(()).action
    else:
        first = fixed[0] if fixed else -1
    actions = [str(first)]
    leaves: list[str] = []
    for answer in (False, True):
        start: _History = ((_KEYS[first], answer),) if first >= 0 else ()
        if fixed is None:
            second = read(start).action if start else -1
        else:
            second = fixed[1] if len(fixed) == 2 else -1
        if second >= 0 and second == first:
            raise ValueError("Repeated acquisition")
        actions.append(str(second))
        for reply in (False, True):
            end = start + ((_KEYS[second], reply),) if second >= 0 else start
            leaves.append(str(read(end).probability))
    return (*actions, *leaves)


def _proposal(mask: int) -> tuple[tuple[int, ...], Problem]:
    if type(mask) is not int or not 0 <= mask < 128:
        raise ValueError("Expected seven proposal bits")
    weights = tuple(
        1 << (2 * (7 - (world ^ mask).bit_count())) for world in _WORLDS
    )
    return weights, Problem(
        prior=tuple(Fraction(weight, 5**7) for weight in weights),
        targets=_TARGETS,
        offers=_OFFERS,
        budget=2 * _COST,
        origins=("raw",),
    )


def frame(mask: int) -> str:
    """Encode a prior and two complete pre-outcome policies as one TSV line.

    Args:
        mask: Seven proposal bits in xy, xz, zy, xw, wy, zw, wz order.

    Returns:
        Mask and prior path probability, then adaptive and ex ante fixed
        blocks. Each block contains the first action, second actions after
        negative and positive replies, and path probabilities for 00, 01,
        10 and 11. Minus one means stop. All posterior probabilities come
        from the domain evaluator, including forced fixed-policy histories.
        No newline, header, realized answer or ground truth is included.

    Raises:
        ValueError: Invalid proposal or inadmissible acquisition history.
    """
    weights, problem = _proposal(mask)
    read = _reviewer(problem)
    return "\t".join(
        (
            str(mask),
            str(read(()).probability),
            *_tree(read, None),
            *_tree(read, _fixed(weights)),
        )
    )


def _contingent(problem: Problem, penalty: Fraction | None) -> tuple[str, ...]:
    def choose(model: Problem, prefix: _History) -> Review:
        return plan(model, prefix, abstention=penalty).review

    return _tree(_reviewer(problem, choose), None)


def paired_frame(mask: int) -> str:
    """Preserve the historical frame then add optimal and decision controls.

    The first 16 columns must be byte-identical to the historical comparison.
    The following blocks are contingent Brier, greedy decision, fixed decision
    and contingent decision. All answers and posteriors remain nominal.
    """
    weights, problem = _proposal(mask)
    penalty = Fraction(1, 4)

    def greedy(model: Problem, prefix: _History) -> Review:
        return immediate(model, prefix, abstention=penalty)

    read = _reviewer(problem, greedy)
    return "\t".join(
        (
            frame(mask),
            *_contingent(problem, None),
            *_tree(read, None),
            *_tree(read, _fixed(weights, penalty)),
            *_contingent(problem, penalty),
        )
    )
