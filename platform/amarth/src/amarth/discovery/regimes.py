"""Private RPCMCI adapter for a predeclared two-regime, lag-one study."""

from dataclasses import dataclass
from importlib.metadata import version
from itertools import pairwise, product
from typing import Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    FiniteFloat,
    TypeAdapter,
    model_validator,
)
from tigramite.independence_tests.parcorr import ParCorr
from tigramite.rpcmci import RPCMCI

from amarth.discovery.breaks import BreakDesign as BreakDesign
from amarth.discovery.breaks import screen_break as screen_break
from amarth.discovery.temporal import Column, Sample, prepare_series, read_cube


class RegimeDesign(BaseModel):
    """Assume within-regime stationarity without assuming a stationary pooled series."""

    model_config = ConfigDict(
        extra="forbid",
        strict=True,
        frozen=True,
        revalidate_instances="always",
        hide_input_in_errors=True,
    )
    columns: tuple[Column, Column]
    step: int = Field(gt=0)
    persistent_two_regimes: bool
    stationary_within_regime: bool
    causal_sufficiency: bool
    faithful: bool
    causal_markov: bool
    lag_one_only: bool
    linear_gaussian: bool
    selection_free: bool
    valid_serial_ci: bool

    @model_validator(mode="after")
    def admit(self) -> Self:
        """Reject a design outside the fixed search and prediction assumptions."""
        if self.columns[0] == self.columns[1] or any(
            name.strip() != name for name in self.columns
        ):
            raise ValueError("Invalid column manifest")
        if not (
            self.persistent_two_regimes
            and self.stationary_within_regime
            and self.causal_sufficiency
            and self.faithful
            and self.causal_markov
            and self.lag_one_only
            and self.linear_gaussian
            and self.selection_free
            and self.valid_serial_ci
        ):
            raise ValueError("Unsupported regime design")
        return self


@dataclass(frozen=True)
class LagOne:
    """One PCMCI cell conditional on a data-selected regime, including self-history."""

    regime: int
    source: int
    target: int
    mark: str
    p_matrix: float
    statistic: float


@dataclass(frozen=True)
class Regimes:
    """Keep optimization weights and the selected solution's final change.

    Successful starts count upstream runs without exceptions, including
    early stops. Only the selected assignment must reach a fixed point.
    Weights have no posterior calibration.
    """

    design: RegimeDesign
    start: int
    weights: tuple[tuple[float, ...], tuple[float, ...]]
    cells: tuple[LagOne, ...]
    successful_starts: int
    last_change: float
    transitions: int


def _cells(regime: int, result: dict[str, object]) -> tuple[LagOne, ...]:
    graph = TypeAdapter(list[list[list[str]]]).validate_python(
        read_cube(result.get("graph"), depth=2), strict=True
    )
    numeric = TypeAdapter(list[list[list[FiniteFloat]]])
    p = numeric.validate_python(
        read_cube(result.get("p_matrix"), depth=2), strict=True
    )
    v = numeric.validate_python(
        read_cube(result.get("val_matrix"), depth=2), strict=True
    )
    cells: list[LagOne] = []
    for i, j in product(range(2), repeat=2):
        mark = graph[i][j][1]
        probability = p[i][j][1]
        statistic = v[i][j][1]
        if graph[i][j][0] or mark not in ("", "-->"):
            raise ValueError("Unexpected regime orientation")
        if not 0 <= probability <= 1 or not -1 <= statistic <= 1:
            raise ValueError("Invalid regime statistic")
        cells.append(LagOne(regime, i, j, mark, probability, statistic))
    return tuple(cells)


def fit_regimes(design: RegimeDesign, sample: Sample) -> Regimes:
    """Retain a fixed-point partition or abstain before attaching any lagged graph.

    Restrict the optimization to two persistent regimes and one allowed switch.
    This is retrospective segmentation. No cell supplies post-selection inference.
    """
    design = RegimeDesign.model_validate(design)
    if len(sample) > 512 or version("ortools") != "9.15.6755":
        raise ValueError("Unsupported RPCMCI profile")
    rows, frame = prepare_series(sample, design.step)
    result = RPCMCI(
        dataframe=frame,
        cond_ind_test=ParCorr(significance="analytic"),
        seed=41,
        verbosity=-1,
    ).run_rpcmci(
        num_regimes=2,
        max_transitions=1,
        switch_thres=0.05,
        num_iterations=10,
        max_anneal=2,
        tau_min=1,
        tau_max=1,
        pc_alpha=0.2,
        alpha_level=0.01,
        n_jobs=1,
    )
    if result is None:
        raise ValueError("No successful regime optimization")
    successful = result["error_free_annealings"]
    changes = result["diff_g_f"][1]
    # The provider fits its graphs before updating the membership weights.
    # An early stop with nonzero movement leaves them on different samples.
    if not 1 <= successful <= 2 or not changes or changes[-1] != 0:
        raise ValueError("Regime assignment did not reach a fixed point")
    weights = result["regimes"]
    if weights.shape != (2, len(rows)):
        raise ValueError("Unexpected regime dimensions")
    first = tuple(float(weights.item(0, i)) for i in range(len(rows)))
    second = tuple(float(weights.item(1, i)) for i in range(len(rows)))
    if min(sum(first), sum(second)) < 32 or any(
        pair not in ((0.0, 1.0), (1.0, 0.0))
        for pair in zip(first, second, strict=True)
    ):
        raise ValueError("Unsupported or fractional regime assignment")
    transitions = sum(a != b for a, b in pairwise(first))
    by_regime = result["causal_results"]
    if transitions != 1 or set(by_regime) != {0, 1}:
        raise ValueError("Inconsistent regime evidence")
    cells = _cells(0, by_regime[0]) + _cells(1, by_regime[1])
    return Regimes(
        design,
        rows[0][0],
        (first, second),
        cells,
        successful,
        float(changes[-1]),
        transitions,
    )
