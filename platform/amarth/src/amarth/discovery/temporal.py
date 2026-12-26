"""Bounded final PCMCI+ and experimental LPCMCI frames for offline review."""

from dataclasses import dataclass
from importlib.metadata import version
from itertools import pairwise, product
from typing import Annotated, Literal, Protocol, Self, runtime_checkable

import numpy as np
from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    FiniteFloat,
    StringConstraints,
    TypeAdapter,
    model_validator,
)
from tigramite.data_processing import DataFrame
from tigramite.independence_tests.parcorr import ParCorr
from tigramite.lpcmci import LPCMCI
from tigramite.pcmci import PCMCI

type Method = Literal["pcmci+", "lpcmci"]
type Column = Annotated[str, StringConstraints(min_length=1, max_length=128)]
type Sample = Annotated[
    tuple[tuple[int, FiniteFloat, FiniteFloat], ...],
    Field(min_length=256, max_length=4096),
]


class Design(BaseModel):
    """Study assumptions for two authorized continuous series on one regular grid."""

    model_config = ConfigDict(
        extra="forbid",
        strict=True,
        frozen=True,
        revalidate_instances="always",
        hide_input_in_errors=True,
    )
    method: Method
    columns: tuple[Column, Column]
    step: int = Field(gt=0)
    stationary: bool
    faithful: bool
    causal_markov: bool
    acyclic_within_tick: bool
    adequate_history: bool
    valid_serial_ci: bool
    selection_free: bool
    linear_gaussian: bool
    causal_sufficiency: bool

    @model_validator(mode="after")
    def admit(self) -> Self:
        """Require the declared assumptions before any provider sees data."""
        if self.columns[0] == self.columns[1] or any(
            name.strip() != name for name in self.columns
        ):
            raise ValueError("Invalid column manifest")
        if not (
            self.stationary
            and self.faithful
            and self.causal_markov
            and self.acyclic_within_tick
            and self.adequate_history
            and self.valid_serial_ci
            and self.selection_free
            and self.linear_gaussian
        ):
            raise ValueError("Unsupported temporal design")
        if self.method == "pcmci+" and not self.causal_sufficiency:
            raise ValueError("PCMCI+ requires causal sufficiency")
        return self


def _integer(value: object) -> object:
    return value.__index__() if isinstance(value, np.integer) else value


type Index = Annotated[int, BeforeValidator(_integer), Field(ge=0, le=1)]
type Offset = Annotated[int, BeforeValidator(_integer), Field(ge=-2, le=0)]
type Occurrence = tuple[Index, Offset]
type Triple = tuple[Occurrence, Index, Index]
type Separators = dict[tuple[Occurrence, Index], list[Occurrence]]


@dataclass(frozen=True)
class Cell:
    """One native matrix entry, including zero-lag placeholders and self-history."""

    source: int
    target: int
    lag: int
    mark: str
    p_matrix: float
    val_matrix: float
    separator: tuple[Occurrence, ...] | None

    @property
    def evidence_kind(
        self,
    ) -> Literal["placeholder", "pcmci_plus", "lpcmci_max"]:
        """Distinguish padding from the statistics of each search method."""
        if self.lag == 0 and self.source == self.target:
            return "placeholder"
        return "lpcmci_max" if self.separator is None else "pcmci_plus"


@dataclass(frozen=True)
class Frame:
    """One final candidate graph. Scores are provider fields without pooled FDR."""

    design: Design
    start: int
    observations: int
    cells: tuple[Cell, ...]
    ambiguous_triples: tuple[Triple, ...] | None


@runtime_checkable
class _Array(Protocol):
    @property
    def shape(self) -> tuple[int, ...]: ...
    def tolist(self) -> object: ...


def read_cube(value: object, *, depth: int) -> object:
    """Check the ordered bivariate tensor axes before parsing native entries."""
    if not isinstance(value, _Array) or value.shape != (2, 2, depth):
        raise ValueError("Unexpected source, target or lag axes")
    return value.tolist()


_MIRRORS = {"": "", "-->": "<--", "<--": "-->", "o-o": "o-o", "x-x": "x-x"}
_LATENT = {
    **_MIRRORS,
    "<->": "<->",
    "o->": "<-o",
    "<-o": "o->",
    "x->": "<-x",
    "<-x": "x->",
    "x-o": "o-x",
    "o-x": "x-o",
}


def _validate_witness(cell: Cell) -> None:
    if cell.evidence_kind == "placeholder":
        default = 0.0 if cell.separator is None else 1.0
        if cell.p_matrix != default or cell.val_matrix != 0.0 or cell.separator:
            raise ValueError("Invalid diagonal placeholder")
    if cell.separator:
        given = set(cell.separator)
        if len(given) != len(cell.separator) or given.intersection(
            {(cell.source, -cell.lag), (cell.target, 0)}
        ):
            raise ValueError("Invalid separating set")


def _decode(design: Design, sample: Sample, raw: dict[str, object]) -> Frame:
    latent = design.method == "lpcmci"
    mirrors = _LATENT if latent else _MIRRORS
    positive = {"", "-->", "o->", "<->", "x->"} if latent else {"", "-->"}
    marks = TypeAdapter(list[list[list[str]]]).validate_python(
        read_cube(raw.get("graph"), depth=3), strict=True
    )
    numeric = TypeAdapter(list[list[list[FiniteFloat]]])
    p = numeric.validate_python(
        read_cube(raw.get("p_matrix"), depth=3), strict=True
    )
    v = numeric.validate_python(
        read_cube(raw.get("val_matrix"), depth=3), strict=True
    )
    logs = None
    triples = None
    if not latent:
        logs = TypeAdapter(Separators).validate_python(
            raw.get("sepsets"), strict=True
        )
        triples = tuple(
            TypeAdapter(list[Triple]).validate_python(
                raw.get("ambiguous_triples"), strict=True
            )
        )
        if len(logs) != 12 or raw.get("conf_matrix") is not None:
            raise ValueError("Unexpected PCMCI+ metadata")
        for (x, offset), middle, y in triples:
            if (
                (x, offset) == (y, 0)
                or not marks[x][middle][-offset]
                or not marks[middle][y][0]
                or marks[x][y][-offset]
            ):
                raise ValueError("Expected an unshielded triple")

    cells: list[Cell] = []
    for i, j, k in product(range(2), range(2), range(3)):
        mark = marks[i][j][k]
        if k:
            if mark not in positive:
                raise ValueError("Invalid lagged endpoint pair")
        elif (
            mirrors.get(mark) != marks[j][i][0]
            or (i == j and mark)
            or p[i][j][0] != p[j][i][0]
            or v[i][j][0] != v[j][i][0]
        ):
            raise ValueError("Invalid contemporaneous endpoints")
        probability, value = p[i][j][k], v[i][j][k]
        if not 0 <= probability <= 1 or not -1 <= value <= 1:
            raise ValueError("Invalid provider statistic")
        separator = None if logs is None else tuple(logs[((i, -k), j)])
        cell = Cell(i, j, k, mark, probability, value, separator)
        _validate_witness(cell)
        cells.append(cell)
    return Frame(design, sample[0][0], len(sample), tuple(cells), triples)


def prepare_series(sample: Sample, step: int) -> tuple[Sample, DataFrame]:
    """Validate regular bivariate observations before any Tigramite call."""
    if version("tigramite") != "5.2.10.1":
        raise ValueError("Unsupported temporal provider")
    rows = TypeAdapter(Sample).validate_python(sample, strict=True)
    if step <= 0 or any(b[0] - a[0] != step for a, b in pairwise(rows)):
        raise ValueError("Irregular observations")
    data = np.asarray([(x, y) for _, x, y in rows], dtype=np.float64)
    try:
        with np.errstate(over="raise", divide="raise", invalid="raise"):
            history = np.column_stack((data[2:], data[1:-1], data[:-2]))
            covariance = np.cov(history, rowvar=False)
            if (
                not np.isfinite(covariance).all()
                or np.linalg.matrix_rank(covariance) != 6
            ):
                raise ValueError("Singular temporal design")
    except (FloatingPointError, np.linalg.LinAlgError) as error:
        raise ValueError("Unstable temporal design") from error
    return rows, DataFrame(data, var_names=("X0", "X1"))


def fit_temporal(design: Design, sample: Sample) -> Frame:
    """Fit one predeclared profile on ordered complete rows without resampling.

    A row holds the recorded time and two observation values in manifest order.
    Provider matrices remain descriptive. This entry point never emits a DAG.
    """
    design = Design.model_validate(design)
    rows, frame = prepare_series(sample, design.step)
    test = ParCorr(significance="analytic")
    if design.method == "pcmci+":
        raw = PCMCI(
            dataframe=frame, cond_ind_test=test, verbosity=0
        ).run_pcmciplus(
            tau_min=0,
            tau_max=2,
            pc_alpha=0.01,
            max_combinations=1,
            contemp_collider_rule="conservative",
            conflict_resolution=True,
            reset_lagged_links=True,
            fdr_method="none",
        )
    else:
        raw = LPCMCI(
            dataframe=frame, cond_ind_test=test, verbosity=0
        ).run_lpcmci(
            tau_min=0,
            tau_max=2,
            pc_alpha=0.01,
            n_preliminary_iterations=1,
            prelim_only=False,
        )
    return _decode(design, rows, raw)
