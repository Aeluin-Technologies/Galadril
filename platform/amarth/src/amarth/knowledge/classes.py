"""Bounded refinement of an admitted CPDAG, separate from estimation."""

from itertools import combinations, product

import networkx as nx
from amarth.discovery.constraint import Matrix, read_endpoints
from amarth.estimation.adjustment import verified_adjustment
from amarth.experiment import Edge, Hypothesis, Investigation, Variable

type Arrow = tuple[str, str]
type Members = tuple[Hypothesis, ...]
type Prices = tuple[tuple[str, str, int], ...]


def _colliders(
    arrows: set[Arrow], skeleton: set[Arrow]
) -> set[tuple[str, str, str]]:
    return {
        (a, b, d)
        for (a, b), (d, e) in combinations(sorted(arrows), 2)
        if b == e and (a, d) not in skeleton and (d, a) not in skeleton
    }


def _orientations(
    names: tuple[str, ...], matrix: Matrix
) -> tuple[set[Arrow], set[Arrow]]:
    fixed: set[Arrow] = set()
    free: set[Arrow] = set()
    for i, j in combinations(range(len(names)), 2):
        a, b = names[i], names[j]
        if matrix[i][j] == 1:
            fixed.add((b, a))
        elif matrix[j][i] == 1:
            fixed.add((a, b))
        elif matrix[i][j] == -1:
            free.add((a, b))
    return fixed, free


def complete(names: tuple[str, ...], raw: Matrix) -> Members:
    """Enumerate exactly the consistent extensions under causal sufficiency.

    The caller supplies CPDAG semantics. A PAG or a partially specified
    arbitrary DAG cannot be given those semantics by inspecting marks.
    Reject excess alternatives before seeing any preferred directions.
    """
    if not 3 <= len(names) <= 4 or len(set(names)) != len(names):
        raise ValueError("Invalid variable universe")
    matrix = read_endpoints(
        [list(row) for row in raw], len(names), circles=False
    )
    fixed, free = _orientations(names, matrix)
    skeleton = fixed | free
    wanted = _colliders(fixed, skeleton)
    graphs: list[Hypothesis] = []
    choices = [((a, b), (b, a)) for a, b in sorted(skeleton)]
    for assignment in product(*choices):
        arrows = set(assignment)
        if _colliders(arrows, skeleton) != wanted:
            continue
        dag: nx.DiGraph[str] = nx.DiGraph()
        dag.add_edges_from(arrows)
        if not nx.is_directed_acyclic_graph(dag):
            continue
        graphs.append(
            Hypothesis(
                name=f"model_{len(graphs)}",
                edges=tuple(
                    Edge(source=a, target=b) for a, b in sorted(arrows)
                ),
                assumptions=(
                    "causal_sufficiency",
                    "markov",
                    "faithfulness",
                    "stable_order",
                ),
            )
        )
    if not 1 <= len(graphs) <= 4:
        raise ValueError("Unsupported number of competing graphs")
    if unanimous(tuple(graphs)) != frozenset(fixed):
        raise ValueError("Marks do not describe the completed class")
    return tuple(graphs)


def unanimous(graphs: Members) -> frozenset[Arrow]:
    """Compute forced directions only for a nonempty class."""
    first, *rest = graphs
    return directions(first).intersection(*(directions(g) for g in rest))


def directions(graph: Hypothesis) -> frozenset[Arrow]:
    """Return the structural directions of one assumed model."""
    return frozenset((edge.source, edge.target) for edge in graph.edges)


def plan_for(
    names: tuple[str, ...], target: str, members: Members
) -> Investigation:
    """Bind the proposed contrast to the specific receiving object."""
    return Investigation(
        version=1,
        variables=tuple(
            Variable(name=name, feature=f"scalar.{name}", node=target)
            for name in names
        ),
        treatment="x",
        outcome="y",
        graphs=members,
        control=0.0,
        intervention=1.0,
    )


def common_set(plan: Investigation) -> tuple[str, ...] | None:
    """Check a common sufficient adjustment, with the scalar no-path refusal."""
    dags = tuple(
        g.adjustment_graph(plan.treatment, plan.outcome) for g in plan.graphs
    )
    if not dags or any(isinstance(d, str) for d in dags):
        return None
    optional = sorted(
        {v.name for v in plan.variables} - {plan.treatment, plan.outcome}
    )
    for count in range(len(optional) + 1):
        for selected in combinations(optional, count):
            if all(
                not isinstance(d, str)
                and verified_adjustment(
                    d, plan.treatment, plan.outcome, selected
                )
                == selected
                for d in dags
            ):
                return selected
    return None


def checks(members: Members, prices: Prices, budget: int) -> tuple[Arrow, ...]:
    """Price a single independent precedence audit, preserving exact ties.

    The design assumes a strict and stable temporal order on adjacent events.
    Minimize worst remaining model count, then price. No posterior is implied.
    """
    if budget < 0 or len(prices) > 6:
        raise ValueError("Invalid review budget")
    ranks: dict[Arrow, tuple[int, int]] = {}
    seen: set[frozenset[str]] = set()
    for a, b, price in prices:
        key = frozenset((a, b))
        if key in seen or len(key) != 2 or price <= 0:
            raise ValueError("Ambiguous review price")
        seen.add(key)
        count = sum((a, b) in directions(g) for g in members)
        if 0 < count < len(members) and price <= budget:
            ranks[a, b] = (max(count, len(members) - count), price)
    return tuple(
        sorted(
            pair
            for pair, score in ranks.items()
            if score == min(ranks.values())
        )
    )
