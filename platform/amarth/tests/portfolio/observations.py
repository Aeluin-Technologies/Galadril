"""Price possibility and grade realized usefulness on independent units."""

import json
from collections import Counter
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from itertools import combinations, permutations
from random import Random

from allocation import PROTOCOL
from amarth.experiment import Edge, Hypothesis, Investigation, Variable
from amarth.observations import Observation, ObservationWindow
from amarth.planning import MarginalDesign, PanelBasis, review_panel
from amarth.study import investigate, plan_revision

_FIELDS = "xmycz"
_NULL = frozenset(("xc", "xz", "xy"))
_MATERIAL = frozenset(("mc", "mz"))
_INDEPENDENT = frozenset(("xc", "xz", "mc", "mz"))
_IMPLIES = (_INDEPENDENT, _INDEPENDENT, frozenset[str](), _NULL)
_DIFFERENCES = tuple(a ^ b for a, b in combinations(_IMPLIES, 2) if a != b)
_BUDGET = 15

type Fields = frozenset[str]
type Cohort = tuple[dict[str, float], ...]


def _cohort(seed: int, size: int) -> Cohort:
    rng = Random(seed)
    units: list[dict[str, float]] = []
    for _ in range(size):
        x, c = rng.gauss(), rng.gauss()
        y = c + 0.1 * rng.gauss()
        m = 0.1 * x + y + 0.1 * rng.gauss()
        z = c + 0.1 * rng.gauss()
        units.append(dict(x=x, m=m, y=y, c=c, z=z))
    return tuple(units)


def _window(seed: int) -> ObservationWindow:
    start = datetime(2026, 1, 1, tzinfo=UTC) + timedelta(days=seed - 914)
    tick = timedelta(seconds=1)
    return ObservationWindow(
        start=start,
        end=start + 64 * tick,
        bucket=tick,
        observations=tuple(
            Observation(
                observation_id=f"u{seed}_{i}",
                graph_node_id="cohort",
                observed_at=start + i * tick,
                observation_type="unit",
                scalar_values=row,
            )
            for i, row in enumerate(_cohort(seed, 64))
        ),
    )


def _rival(name: str, edges: str, latent: tuple[str, ...] = ()) -> Hypothesis:
    return Hypothesis(
        name=name,
        latent=latent,
        edges=tuple(
            Edge(source=edge[0], target=edge[1]) for edge in edges.split()
        ),
    )


def _documents() -> tuple[str, str, str]:
    plan = Investigation(
        version=1,
        variables=tuple(Variable(name=k, feature=f"unit.{k}") for k in _FIELDS),
        treatment="x",
        outcome="y",
        control=0.0,
        intervention=1.0,
        graphs=(
            _rival("hidden", "ux um my cz cy", ("u",)),
            _rival("forward", "xm my cz cy"),
            _rival("reverse", "mx zm zc cy"),
            _rival("collider", "xm ym cz cy"),
        ),
    )
    parent = investigate(plan, _window(914)).model_dump_json()
    run = sha256(parent.encode()).hexdigest()
    child = plan.model_copy(update={"previous_run": run})
    guide = plan_revision(child, 1.0, parent)
    raw = investigate(
        child, _window(915), predecessor=guide.predecessor, revision_plan=guide
    )
    return run, parent, raw.model_dump_json()


def _reference(prices: dict[str, int]) -> tuple[Fields, Fields]:
    def price(fields: Fields | str) -> int:
        return sum(prices[name] for name in fields)

    eligible = (
        frozenset(fields)
        for size in range(1, len(_FIELDS) + 1)
        for fields in combinations(_FIELDS, size)
        if all(
            any(set(pair) <= set(fields) for pair in group)
            for group in _DIFFERENCES
        )
    )
    greedy = frozenset(
        name for group in _DIFFERENCES for name in min(group, key=price)
    )
    return min(eligible, key=price), greedy


def _review(docs: tuple[str, str, str], prices: dict[str, int]) -> Fields:
    run, parent, child = docs
    basis = PanelBasis(
        profile="fixed_observational_panel_v1",
        parent_run=run,
        parent_sha256=sha256(parent.encode()).hexdigest(),
        child_sha256=sha256(child.encode()).hexdigest(),
        protocol_sha256=PROTOCOL,
        prices=tuple(prices.items()),
        accounting_unit="credit",
        available=_BUDGET,
        marginal=MarginalDesign(
            profile="paired_concordance_v1", minimum_tau_bps=5000, subjects=512
        ),
    )
    result = review_panel(*docs, basis, basis.digest())
    (pending,) = result.follow_up.requests
    if (pending.no_path, pending.path_possible) != ("hidden", "forward"):
        raise AssertionError("Lost observationally unresolved pair")
    quote = result.quote
    if quote is None or quote.power is None or not quote.requires_review:
        raise AssertionError("Missing or executable quote")
    family = {frozenset(pair) for pair in quote.power.family}
    if (
        family != {frozenset(pair) for pair in _NULL | _MATERIAL}
        or quote.power.critical_imbalance != 64
    ):
        raise AssertionError("Incorrect multiplicity family or boundary")
    (panel,) = quote.panels
    cost = sum(prices[name] for name in panel)
    if cost != quote.cost or quote.meets_design != (cost <= _BUDGET):
        raise AssertionError("Invalid budget decision")
    return frozenset(panel)


def _challenge(units: Cohort, pair: str) -> bool:
    x, y = pair
    imbalance = 0
    for a, b in zip(units[::2], units[1::2], strict=True):
        difference = (a[x] - b[x]) * (a[y] - b[y])
        imbalance += int(difference > 0) - int(difference < 0)
    return abs(imbalance) >= 64


def _grade(
    fields: Fields, prices: dict[str, int], units: Cohort, counts: Counter[str]
) -> tuple[int, bool, bool]:
    cost = sum(prices[name] for name in fields)
    counts["quoted"] += cost
    if cost > _BUDGET:
        counts["abstained"] += 1
        counts["no_detection"] += 1
        return cost, False, False
    counts["spent"] += cost
    rejected = {
        pair
        for pair in _NULL | _MATERIAL
        if set(pair) <= fields and _challenge(units, pair)
    }
    hit = bool(_MATERIAL & rejected)
    false = bool(_NULL & rejected)
    counts["correct"] += int(hit)
    counts["false"] += int(false)
    counts["no_detection"] += int(not hit)
    return cost, hit, false


def check_observations() -> int:
    """Compare funded outcomes over every tariff with no basis selection by outcome."""
    docs = _documents()
    exact: Counter[str] = Counter()
    greedy: Counter[str] = Counter()
    paired: Counter[str] = Counter()
    rows: list[tuple[int, int, bool, bool, int, bool, bool]] = []
    for i, tariff in enumerate(permutations((1, 2, 4, 8, 16))):
        prices: dict[str, int] = dict(zip(_FIELDS, tariff, strict=True))
        optimum, local = _reference(prices)
        panel = _review(docs, prices)
        if panel != optimum:
            raise AssertionError(("Non-optimal panel", i))
        units = _cohort(840000 + i, 512)
        a = _grade(panel, prices, units, exact)
        b = _grade(local, prices, units, greedy)
        paired["tie" if a[1] == b[1] else "win" if a[1] else "loss"] += 1
        rows.append((i, *a, *b))
    print(
        "portfolio.panels", json.dumps([exact, greedy, paired], sort_keys=True)
    )
    print("portfolio.tariffs", json.dumps(rows, separators=(",", ":")))
    return len(rows)
