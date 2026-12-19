"""Conditional replay of a fixed forecast path."""

from collections.abc import Mapping
from dataclasses import dataclass
from math import isfinite
from random import Random

from amarth.scenario_contract import Data, Kernel, Method, Stage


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


class ConditionalForecast:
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
