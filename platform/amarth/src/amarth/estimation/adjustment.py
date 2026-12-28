"""Structural obligations shared by scalar identification and receipt replay."""

from collections.abc import Hashable

import networkx as nx

type Dag = nx.DiGraph[Hashable]


def verified_adjustment(
    dag: Dag, treatment: str, outcome: str, selected: tuple[str, ...] | None
) -> tuple[str, ...] | None:
    """Check a complete conditioning set including any effect modifier.

    An explicit empty set can close every backdoor path. Missing evidence
    cannot. Descendants must be checked before cutting the causal paths.
    """
    if selected is None or len(set(selected)) != len(selected):
        return None
    for node in selected:
        if node not in dag or node in (treatment, outcome):
            return None
        if nx.has_path(dag, treatment, node):
            return None

    backdoor = dag.copy()
    backdoor.remove_edges_from(dag.out_edges(treatment))
    if not nx.is_d_separator(backdoor, {treatment}, {outcome}, set(selected)):
        return None
    return tuple(sorted(selected))


def adjustment_detail(variables: tuple[str, ...]) -> str:
    """Encode the sorted joint set. Scalar names exclude delimiters."""
    return f"dowhy_backdoor:[{','.join(variables)}]"


def replay_adjustment(
    dag: Dag,
    treatment: str,
    outcome: str,
    detail: str,
    modifier: str | None,
) -> None:
    """Require the canonical evidence and recheck the declared backdoor claim."""
    body = detail.removeprefix("dowhy_backdoor:[").removesuffix("]")
    selected = tuple(body.split(",")) if body else ()
    checked = verified_adjustment(dag, treatment, outcome, selected)
    if checked is None or detail != adjustment_detail(checked):
        raise ValueError("Invalid backdoor evidence")
    if modifier is not None and (
        modifier not in checked or not dag.has_edge(modifier, outcome)
    ):
        raise ValueError("Expected the pre-treatment modifier in the joint set")
