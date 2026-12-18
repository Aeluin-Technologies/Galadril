"""Constrain simulated interventions to the observed joint support."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from math import fsum
from random import Random
from typing import Annotated, Literal

import networkx as nx
import numpy as np
import pandas as pd
from pydantic import BaseModel, ConfigDict, Field

from amarth.scenario_contract import (
    Data,
    Kernel,
    Method,
    Name,
    Stage,
)
from amarth.simulation import WhatIfSimulator

_ASSUMPTIONS = ("causal_sufficiency", "independent_errors", "linear_additive")


class _Structure(BaseModel):
    model_config = ConfigDict(
        extra="forbid", frozen=True, hide_input_in_errors=True
    )
    edges: Annotated[
        tuple[tuple[Name, Name], ...], Field(min_length=1, max_length=20)
    ]
    assumptions: Annotated[tuple[Name, ...], Field(max_length=16)]

    def graph(self, stage: Stage, data: Data) -> nx.DiGraph[str]:
        dag: nx.DiGraph[str] = nx.DiGraph()
        dag.add_edges_from(self.edges)
        actions = set(stage.inputs.values())
        outputs = set(stage.outputs.values())
        if (
            not set(_ASSUMPTIONS).issubset(self.assumptions)
            or not nx.is_directed_acyclic_graph(dag)
            or not set(dag).issubset(data.columns)
            or not 1 <= len(actions) <= 2
            or len(actions) != len(stage.inputs)
            or not outputs
            or actions & outputs
            or not (actions | outputs) <= set(dag)
            or not all(
                any(nx.has_path(dag, x, y) for x in actions) for y in outputs
            )
        ):
            raise ValueError("Joint intervention not identified")
        return dag


type _Point = tuple[float, float]


def _cross(a: _Point, b: _Point, c: _Point) -> float:
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _chain(points: list[_Point]) -> list[_Point]:
    """Build one monotone chain of the empirical joint support."""
    chain: list[_Point] = []
    for point in points:
        while len(chain) >= 2 and _cross(chain[-2], chain[-1], point) <= 0:
            chain.pop()
        chain.append(point)
    return chain[:-1]


@dataclass(frozen=True, slots=True)
class _Response:
    ports: tuple[str, ...]
    hull: tuple[_Point, ...]
    anchors: tuple[_Point, ...]
    outcomes: tuple[tuple[str, tuple[float, ...]], ...]

    def _weights(self, point: _Point) -> tuple[float, ...]:
        a, b = self.anchors[:2]
        if len(self.ports) == 1:
            if not a[0] <= point[0] <= b[0]:
                raise ValueError("Unsupported intervention")
            distance = (point[0] - a[0]) / (b[0] - a[0])
            return (1.0 - distance, distance)
        if any(
            _cross(self.hull[i - 1], corner, point) < 0
            for i, corner in enumerate(self.hull)
        ):
            raise ValueError("Unsupported joint intervention")
        c = self.anchors[2]
        area = _cross(a, b, c)
        return (
            _cross(point, b, c) / area,
            _cross(a, point, c) / area,
            _cross(a, b, point) / area,
        )

    def advance(
        self,
        inputs: Mapping[str, float],
        previous: Mapping[str, float],
        tick: int,
        rng: Random,
    ) -> Mapping[str, float]:
        point = (
            inputs[self.ports[0]],
            inputs[self.ports[1]] if len(self.ports) == 2 else 0.0,
        )
        weights = self._weights(point)
        return {
            key: fsum(w * y for w, y in zip(weights, values, strict=True))
            for key, values in self.outcomes
        }


def _support(
    treatments: tuple[str, ...], data: Data
) -> tuple[tuple[_Point, ...], tuple[_Point, ...]]:
    x = data.columns[treatments[0]]
    if len(treatments) == 1:
        if min(x) == max(x):
            raise ValueError("Constant treatment")
        return (), ((min(x), 0.0), (max(x), 0.0))
    z = data.columns[treatments[1]]
    points = sorted(set(zip(x, z, strict=True)))
    hull = tuple(_chain(points) + _chain(points[::-1]))
    if not 3 <= len(hull) <= 256:
        raise ValueError("Invalid joint support")
    a, b = hull[0], max(hull)
    c = max(hull, key=lambda p: abs(_cross(a, b, p)))
    return hull, (a, b, c)


def _observations(
    dag: nx.DiGraph[str], data: Data, treatments: tuple[str, ...]
) -> pd.DataFrame:
    sizes = {len(data.columns[name]) for name in dag}
    if len(sizes) != 1 or min(sizes) < max(16, len(dag) + 1):
        raise ValueError("Insufficient causal evidence")
    frame = pd.DataFrame({name: data.columns[name] for name in dag})
    for node in dag:
        parents = list(dag.predecessors(node))
        # A treatment must also have residual variation given its parents.
        if node in treatments:
            parents.append(node)
        if parents:
            design = frame.loc[:, parents].to_numpy(dtype=np.float64)
            if np.linalg.matrix_rank(design - design.mean(axis=0)) != len(
                parents
            ):
                raise ValueError("Singular causal mechanism")
    return frame


@dataclass(frozen=True, slots=True)
class CausalResponse:
    """Fit one structural response surface for a joint intervention."""

    mode: Literal["intervention", "counterfactual"]

    @property
    def contract(self) -> Method:
        return Method(
            name=self.mode,
            version="1",
            capabilities=("joint_do", "additive_noise_replay"),
            assumptions=_ASSUMPTIONS,
            requirements=(
                "observed_acyclic_graph",
                "full_rank",
                "joint_exposure_support",
                "sixteen_units",
            ),
            modifiable=("*",),
            work=32,
            execution="last_factual_unit"
            if self.mode == "counterfactual"
            else "empirical_population_mean",
            semantics="counterfactual"
            if self.mode == "counterfactual"
            else "causal_intervention",
            uncertainty=(),
            stochastic=False,
        )

    def prepare(self, stage: Stage, data: Data) -> Kernel:
        dag = _Structure.model_validate(stage.options).graph(stage, data)
        treatments = tuple(stage.inputs.values())
        frame = _observations(dag, data, treatments)
        hull, anchors = _support(treatments, data)
        model = WhatIfSimulator.fit(frame, dag)
        factual = frame.tail(1) if self.mode == "counterfactual" else frame
        # Under linear additive mechanisms the joint response is affine.
        # Evaluate the full simultaneous intervention at supported anchors
        # once, including blocked paths and the same factual disturbances.
        responses = [
            model.counterfactual(
                factual,
                dict(zip(treatments, point[: len(treatments)], strict=True)),
            )
            for point in anchors
        ]
        outcomes = tuple(
            (key, tuple(float(response[node].mean()) for response in responses))
            for key, node in stage.outputs.items()
        )
        return _Response(tuple(stage.inputs), hull, anchors, outcomes)
