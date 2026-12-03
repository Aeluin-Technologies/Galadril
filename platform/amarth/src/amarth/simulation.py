"""DoWhy graphical causal model adapter for what-if simulation."""

from __future__ import annotations

from collections.abc import Callable, Hashable, Iterator
from dataclasses import dataclass
from typing import TYPE_CHECKING, overload

import networkx as nx
import pandas as pd
from dowhy import gcm, graph

if TYPE_CHECKING:
    _NetworkXGraph = nx.DiGraph[Hashable]
else:
    _NetworkXGraph = nx.DiGraph


class _DoWhyGraph(_NetworkXGraph):
    """NetworkX graph accepting DoWhy's name for a predecessor lookup."""

    @overload
    def predecessors(self, n: Hashable) -> Iterator[Hashable]: ...

    @overload
    def predecessors(self, node: Hashable) -> Iterator[Hashable]: ...

    def predecessors(
        self,
        *keys: Hashable,
        n: Hashable | None = None,
        node: Hashable | None = None,
    ) -> Iterator[Hashable]:
        if len(keys) == 1 and n is None and node is None:
            return super().predecessors(keys[0])
        if not keys:
            if node is None and n is not None:
                return super().predecessors(n)
            if node is not None and n is None:
                return super().predecessors(node)
        raise TypeError("predecessors requires exactly one node")


@dataclass(frozen=True, slots=True)
class WhatIfSimulator:
    """Runs interventions and counterfactuals against a fitted continuous SCM.

    DoWhy and the simulator share the same private NetworkX graph.
    """

    _model: gcm.InvertibleStructuralCausalModel
    _graph: _DoWhyGraph

    @classmethod
    def fit[Node: Hashable](
        cls, frame: pd.DataFrame, dag: nx.DiGraph[Node]
    ) -> WhatIfSimulator:
        """Fits additive-noise mechanisms for a discovered causal DAG.

        The graph's node keys identify columns in the frame and are preserved.
        Non-root mechanisms allow recovering noise from factual observations.

        Raises:
            ValueError: The graph is cyclic, has nodes absent from the frame,
                or has a node whose parent labels cannot be ordered.
        """
        if not nx.is_directed_acyclic_graph(dag):
            raise ValueError("counterfactual simulation requires a DAG")
        missing = set(dag.nodes).difference(frame.columns)
        if missing:
            raise ValueError(
                f"causal graph variables are absent from data: {sorted(missing, key=str)}"
            )

        causal_graph = _DoWhyGraph()
        causal_graph.graph.update(dag.graph)
        causal_graph.add_nodes_from(dag.nodes(data=True))
        causal_graph.add_edges_from(dag.edges(data=True))
        model = gcm.InvertibleStructuralCausalModel(causal_graph)

        for node in nx.topological_sort(dag):
            parent_count = dag.in_degree(node)
            if parent_count == 0:
                model.set_causal_mechanism(node, gcm.EmpiricalDistribution())
            else:
                if parent_count > 1:
                    try:
                        graph.get_ordered_predecessors(causal_graph, node)
                    except TypeError as error:
                        raise ValueError(
                            "causal parents of each node must be mutually orderable"
                        ) from error

                model.set_causal_mechanism(
                    node,
                    gcm.AdditiveNoiseModel(gcm.ml.create_linear_regressor()),
                )
        gcm.fit(model, frame.loc[:, list(dag.nodes)])
        return cls(_model=model, _graph=causal_graph)

    def intervene(
        self, interventions: dict[str, float], sample_count: int = 1_000
    ) -> pd.DataFrame:
        """Generates downstream states under atomic antecedent interventions."""
        if sample_count <= 0:
            raise ValueError("sample_count must be positive")
        unknown = set(interventions).difference(self._graph.nodes)
        if unknown:
            raise ValueError(f"unknown intervention nodes: {sorted(unknown)}")

        return gcm.interventional_samples(
            self._model,
            {
                node: _constant_intervention(value)
                for node, value in interventions.items()
            },
            num_samples_to_draw=sample_count,
        )

    def counterfactual(
        self,
        observation: pd.DataFrame,
        interventions: dict[str, float],
    ) -> pd.DataFrame:
        """Replays an observed state after changing antecedent values."""
        return gcm.counterfactual_samples(
            self._model,
            {
                node: _constant_intervention(value)
                for node, value in interventions.items()
            },
            observed_data=observation,
        )

    def remove_antecedent(
        self,
        frame: pd.DataFrame,
        antecedent: str,
        sample_count: int = 1_000,
    ) -> pd.DataFrame:
        """Refits the downstream SCM after structurally deleting an antecedent."""
        if antecedent not in self._graph:
            raise ValueError(f"unknown antecedent node: {antecedent}")

        reduced_graph = nx.subgraph_view(
            self._graph, filter_node=lambda node: node != antecedent
        )
        reduced_frame = frame.drop(columns=[antecedent])
        reduced_model = WhatIfSimulator.fit(reduced_frame, reduced_graph)
        return reduced_model.intervene({}, sample_count=sample_count)


def _constant_intervention(value: float) -> Callable[[object], float]:
    """Ignores the factual input and fixes a node to the requested value."""

    def intervene(_observed: object) -> float:
        return value

    return intervene
