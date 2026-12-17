"""Discrete events, causal responses and conditional forecast kernels."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from heapq import heapreplace
from math import fsum, isfinite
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
    Simulator,
    Stage,
)
from amarth.simulation import WhatIfSimulator

_QUEUE_PORTS = ("jobs", "interval", "first", "second", "serversA", "serversB")
_QUEUE_MEASURES = ("waitA", "waitB", "makespan")


def _count(value: float, limit: int) -> int:
    if not 1 <= value <= limit or int(value) != value:
        raise ValueError("Invalid discrete resource count")
    return int(value)


class _Queue:
    """Schedule an independent cohort each tick using two FCFS service stations."""

    contract = Method(
        name="queue",
        version="1",
        capabilities=("discrete_events", "resource_capacity", "waiting_times"),
        assumptions=(
            "deterministic_service",
            "regular_arrivals",
            "empty_initial_queues",
            "first_come_first_served",
        ),
        requirements=(
            "positive_service_times",
            "up_to_256_jobs",
            "up_to_64_parallel_servers",
        ),
        modifiable=_QUEUE_PORTS,
        execution="independent_cohort_per_tick",
        work=256,
        semantics="simulated",
        uncertainty=(),
        stochastic=False,
    )

    def prepare(self, stage: Stage, data: Data) -> Kernel:
        if (
            stage.options
            or stage.inputs.keys() != set(_QUEUE_PORTS)
            or stage.outputs.keys() != set(_QUEUE_MEASURES)
        ):
            raise ValueError("Invalid queue bindings")
        return self

    def advance(
        self,
        inputs: Mapping[str, float],
        previous: Mapping[str, float],
        tick: int,
        rng: Random,
    ) -> Mapping[str, float]:
        interval, first, second = (
            inputs["interval"],
            inputs["first"],
            inputs["second"],
        )
        if not (
            all(map(isfinite, (interval, first, second)))
            and interval >= 0
            and first > 0
            and second > 0
        ):
            raise ValueError("Invalid service times")
        jobs = _count(inputs["jobs"], 256)
        a = [0.0] * _count(inputs["serversA"], 64)
        b = [0.0] * _count(inputs["serversB"], 64)
        wait_a = wait_b = 0.0
        # Identical servers and constant service preserve order. Each heap
        # contains the next release event for each server in its station.
        for job in range(jobs):
            arrival = job * interval
            start = max(arrival, a[0])
            exit_a = start + first
            heapreplace(a, exit_a)
            transfer = max(exit_a, b[0])
            heapreplace(b, transfer + second)
            wait_a += start - arrival
            wait_b += transfer - exit_a
        return {
            "waitA": wait_a / jobs,
            "waitB": wait_b / jobs,
            "makespan": max(b),
        }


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
class _Causal:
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


@dataclass(frozen=True, slots=True)
class _ShiftedCurve:
    initial: float
    points: tuple[float, ...]

    def advance(
        self,
        inputs: Mapping[str, float],
        previous: Mapping[str, float],
        tick: int,
        rng: Random,
    ) -> Mapping[str, float]:
        if inputs["curve"] != self.initial or not 1 <= tick <= len(self.points):
            raise ValueError("Invalid forecast reference")
        return {"result": self.points[tick - 1] + inputs["shift"]}


class _ConditionalForecast:
    """Replay observed partition forecast points under an additive path shift."""

    contract = Method(
        name="conditional_forecast",
        version="1",
        capabilities=("forecast_replay", "additive_shift"),
        assumptions=("fixed_forecast_path", "common_units"),
        requirements=("partition_forecast", "complete_horizon"),
        modifiable=("shift",),
        execution="per_tick",
        semantics="conditional_forecast",
        uncertainty=(),
        stochastic=False,
    )

    def prepare(self, stage: Stage, data: Data) -> Kernel:
        if (
            stage.options
            or stage.inputs.keys() != {"curve", "shift"}
            or stage.outputs.keys() != {"result"}
        ):
            raise ValueError("Invalid forecast bindings")
        source = stage.inputs["curve"]
        points = data.curves.get(source, ())
        if (
            source not in data.values
            or source in (stage.inputs["shift"], stage.outputs["result"])
            or not 1 <= data.horizon <= len(points)
            or not all(map(isfinite, points[: data.horizon]))
        ):
            raise ValueError("Missing or unusable forecast")
        return _ShiftedCurve(data.values[source], points[: data.horizon])


def scientific_methods() -> tuple[Simulator, ...]:
    """Supply trusted scientific implementations for composition by the host."""
    return (
        _Queue(),
        _Causal("intervention"),
        _Causal("counterfactual"),
        _ConditionalForecast(),
    )
