"""Apply the official and Amarth routes to the same frozen assignment."""

from __future__ import annotations

from collections.abc import Hashable
from dataclasses import dataclass
from importlib.metadata import version
from math import isclose
from time import perf_counter_ns
from typing import Protocol, runtime_checkable

import networkx as nx
import pandas as pd
from amarth import DowhyEstimator
from dowhy import CausalModel
from pydantic import FiniteFloat, TypeAdapter
from science.registers.decisions import contrast, loss


class _Model(Protocol):
    def identify_effect(
        self, *, proceed_when_unidentifiable: bool
    ) -> object: ...

    def estimate_effect(
        self, estimand: object, /, *, method_name: str, test_significance: bool
    ) -> object: ...


@runtime_checkable
class _Identified(Protocol):
    def get_adjustment_set(self) -> object: ...


@runtime_checkable
class _Estimate(Protocol):
    @property
    def value(self) -> object: ...


@dataclass(frozen=True, slots=True)
class Fit:
    """One conditional contrast or a refusal with its full loss."""

    assignments: tuple[int | None, ...]
    status: str
    empirical: float | None
    amarth: float | None
    official: float | None
    capped_loss: float
    adapter_ns: int
    direct_ns: int


def _direct(frame: pd.DataFrame, graph: nx.DiGraph[Hashable]) -> float:
    model: _Model = CausalModel(
        data=frame, treatment="exposure", outcome="response", graph=graph
    )
    target = model.identify_effect(proceed_when_unidentifiable=False)
    if not isinstance(target, _Identified) or target.get_adjustment_set() != []:
        raise ValueError("Unexpected adjustment in the direct route")
    estimate = model.estimate_effect(
        target, method_name="backdoor.linear_regression", test_significance=True
    )
    if not isinstance(estimate, _Estimate):
        raise ValueError("Missing direct estimate")
    return TypeAdapter(FiniteFloat).validate_python(estimate.value, strict=True)


def fit(assigned: tuple[int | None, ...], responses: tuple[float, ...]) -> Fit:
    """Never infer exposure for unresolved units or change the estimand."""
    empirical = contrast(assigned, responses)
    if empirical is None:
        reason = "unresolved" if None in assigned else "no_overlap"
        return Fit(assigned, reason, None, None, None, loss(None), 0, 0)
    if version("dowhy") != "0.14":
        raise ValueError("Unexpected DoWhy release")
    frame = pd.DataFrame({"exposure": assigned, "response": responses})
    graph: nx.DiGraph[Hashable] = nx.DiGraph([("exposure", "response")])
    start = perf_counter_ns()
    result = DowhyEstimator(refutation_simulations=0).estimate_effect(
        frame.copy(), graph.copy(), "exposure", "response"
    )
    between = perf_counter_ns()
    direct = _direct(frame, graph)
    end = perf_counter_ns()
    if (
        result is None
        or result.method_name != "backdoor.linear_regression"
        or result.adjustment != ()
        or not isclose(result.ate, empirical, abs_tol=1e-9, rel_tol=0)
        or not isclose(direct, empirical, abs_tol=1e-9, rel_tol=0)
    ):
        raise ValueError("Provider and complete-cohort contrast disagree")
    return Fit(
        assigned,
        "conditional",
        empirical,
        result.ate,
        direct,
        loss(result.ate),
        between - start,
        end - between,
    )
