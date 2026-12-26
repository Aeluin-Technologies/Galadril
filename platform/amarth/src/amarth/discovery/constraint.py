"""Opt-in causal-learn adapters for admitted, independent Gaussian rows."""

from dataclasses import dataclass
from importlib import import_module
from importlib.metadata import version
from itertools import combinations
from typing import (
    Annotated,
    Literal,
    Protocol,
    Self,
    TypedDict,
    runtime_checkable,
)

import numpy as np
from numpy.typing import NDArray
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

type Rows = tuple[tuple[float, ...], ...]
type Matrix = tuple[tuple[int, ...], ...]
type Data = NDArray[np.float64]
type Method = Literal["pc", "fci", "ges"]
type Column = Annotated[str, StringConstraints(min_length=1, max_length=128)]


class StaticDesign(BaseModel):
    """Caller declarations for one authorized, already projected static sample.

    Assumptions are required inputs, never conclusions drawn from the data.
    Preserve the exact variable order used for the anonymous provider columns.
    """

    model_config = ConfigDict(
        strict=True, frozen=True, extra="forbid", revalidate_instances="always"
    )
    method: Method
    columns: tuple[Column, ...] = Field(min_length=3, max_length=4)
    independent_sampling_units: bool
    acyclic: bool
    faithful: bool
    linear_gaussian: bool
    selection_free: bool
    causal_sufficiency: bool

    @model_validator(mode="after")
    def admit(self) -> Self:
        """Reject ambiguous variables and unsupported scientific designs."""
        if len(set(self.columns)) != len(self.columns) or any(
            name != name.strip() for name in self.columns
        ):
            raise ValueError("Invalid column manifest")
        if not (
            self.independent_sampling_units
            and self.acyclic
            and self.faithful
            and self.linear_gaussian
            and self.selection_free
        ):
            raise ValueError("Unsupported static design")
        if self.method != "fci" and not self.causal_sufficiency:
            raise ValueError("PC and GES require causal sufficiency")
        return self


class _Array(Protocol):
    def tolist(self) -> object: ...


class _Graph(Protocol):
    @property
    def graph(self) -> _Array: ...


class _PcResult(Protocol):
    @property
    def G(self) -> _Graph: ...
    @property
    def sepset(self) -> _Array: ...


@runtime_checkable
class _Pc(Protocol):
    def pc(
        self,
        data: Data,
        *,
        alpha: float,
        indep_test: str,
        stable: bool,
        uc_rule: int,
        uc_priority: int,
        show_progress: bool,
    ) -> _PcResult: ...


def _data(rows: Rows, width: int) -> Data:
    if version("causal-learn") != "0.1.4.8":
        raise ValueError("Unsupported causal-learn version")
    if not 256 <= len(rows) <= 4096:
        raise ValueError("Unsupported dimensions")
    if any(len(row) != width for row in rows):
        raise ValueError("Rows disagree with the column manifest")
    values = TypeAdapter(tuple[tuple[FiniteFloat, ...], ...]).validate_python(
        rows, strict=True
    )
    data = np.asarray(values, dtype=np.float64)
    # Fisher-Z inverts correlation submatrices. GES works from covariances.
    # Even finite, full-rank inputs can overflow in the provider's products.
    try:
        with np.errstate(over="raise", divide="raise", invalid="raise"):
            covariance = np.cov(data, rowvar=False)
            if not np.isfinite(covariance).all():
                raise ValueError("Nonfinite covariance")
            if np.linalg.matrix_rank(covariance, hermitian=True) != width:
                raise ValueError("Singular covariance")
            np.linalg.cholesky(covariance)
    except (FloatingPointError, np.linalg.LinAlgError) as error:
        raise ValueError("Unstable covariance") from error
    return data


def read_endpoints(raw: object, width: int, *, circles: bool) -> Matrix:
    """Validate the complete row endpoint matrix before conversion."""
    values = TypeAdapter(list[list[int]]).validate_python(raw, strict=True)
    if len(values) != width or any(len(row) != width for row in values):
        raise ValueError("Invalid endpoint axes")
    allowed = {-1, 0, 1, 2} if circles else {-1, 0, 1}
    for i, row in enumerate(values):
        for j, code in enumerate(row):
            if (
                code not in allowed
                or (i == j and code != 0)
                or (code == 0) != (values[j][i] == 0)
                or (not circles and code == values[j][i] == 1)
            ):
                raise ValueError("Invalid endpoint pair")
    return tuple(tuple(row) for row in values)


def _pc(data: Data) -> _PcResult:
    module = import_module("causallearn.search.ConstraintBased.PC")
    if not isinstance(module, _Pc):
        raise ValueError("Unavailable PC")
    return module.pc(
        data,
        alpha=0.01,
        indep_test="fisherz",
        stable=True,
        uc_rule=0,
        uc_priority=2,
        show_progress=False,
    )


class _GesResult(TypedDict):
    G: _Graph
    score: object


@runtime_checkable
class _Ges(Protocol):
    def ges(
        self, X: Data, *, score_func: str, lambda_value: float
    ) -> _GesResult: ...


type Separator = tuple[int, int, tuple[int, ...]]
type WorkerEdge = tuple[int, int, int, int, tuple[str, ...]]


@dataclass(frozen=True)
class Static:
    """Candidate marks and method-specific evidence, without identification."""

    design: StaticDesign
    matrix: Matrix
    separators: tuple[Separator, ...] | None
    edges: tuple[WorkerEdge, ...]
    tests: tuple[tuple[Separator, float], ...]
    bic_score: float | None = None

    @property
    def family(self) -> Literal["CPDAG", "PAG"]:
        """Return the target graph family, without certifying class membership."""
        return "PAG" if self.design.method == "fci" else "CPDAG"


class _Node(Protocol):
    def get_name(self) -> str: ...


class _Property(Protocol):
    @property
    def name(self) -> str: ...


class _End(Protocol):
    @property
    def value(self) -> int: ...


class _Edge(Protocol):
    def get_node1(self) -> _Node: ...
    def get_node2(self) -> _Node: ...
    def get_endpoint1(self) -> _End: ...
    def get_endpoint2(self) -> _End: ...
    @property
    def properties(self) -> list[_Property]: ...


@runtime_checkable
class _Fci(Protocol):
    def fci(
        self,
        data: Data,
        *,
        independence_test_method: str,
        alpha: float,
        depth: int,
        max_path_length: int,
        show_progress: bool,
    ) -> tuple[_Graph, list[_Edge]]: ...


class _Ci(Protocol):
    def __call__(self, x: int, y: int, given: tuple[int, ...]) -> float: ...


@runtime_checkable
class _Cit(Protocol):
    def CIT(self, data: Data, method: str) -> _Ci: ...


def _table(data: Data, width: int) -> tuple[tuple[Separator, float], ...]:
    module = import_module("causallearn.utils.cit")
    if not isinstance(module, _Cit):
        raise ValueError("Missing Fisher Z")
    test = module.CIT(data, method="fisherz")
    records: list[tuple[Separator, float]] = []
    for x, y in combinations(range(width), 2):
        others = tuple(z for z in range(width) if z not in (x, y))
        for depth in range(width - 1):
            for given in combinations(others, depth):
                value = float(test(x, y, given))
                if not 0 <= value <= 1:
                    raise ValueError("Nonfinite CI result")
                records.append(((x, y, given), value))
    return tuple(records)


def _column_index(value: object) -> object:
    # Skeleton discovery can retain NumPy scalars inside object-array tuples.
    return value.__index__() if isinstance(value, np.integer) else value


type _ColumnIndex = Annotated[int, BeforeValidator(_column_index)]


def read_separators(raw: object, width: int) -> tuple[Separator, ...]:
    """Keep ordered PC reports, including repeated separators."""
    logs = TypeAdapter(
        list[list[list[tuple[_ColumnIndex, ...]] | None]]
    ).validate_python(raw, strict=True)
    if len(logs) != width or any(len(row) != width for row in logs):
        raise ValueError("Invalid separator axes")
    output: list[Separator] = []
    for x, row in enumerate(logs):
        for y, groups in enumerate(row):
            for group in groups or ():
                if (
                    x == y
                    or len(set(group)) != len(group)
                    or any(z in (x, y) or not 0 <= z < width for z in group)
                ):
                    raise ValueError("Invalid separator")
                output.append((x, y, group))
    return tuple(output)


def read_edges(items: list[_Edge], matrix: Matrix) -> tuple[WorkerEdge, ...]:
    """Validate a companion edge list against the row endpoint matrix."""
    names = {f"X{i + 1}": i for i in range(len(matrix))}
    expected = {
        (i, j) for i, j in combinations(range(len(matrix)), 2) if matrix[i][j]
    }
    results: list[WorkerEdge] = []
    for edge in items:
        x = names.get(edge.get_node1().get_name())
        y = names.get(edge.get_node2().get_name())
        if x is None or y is None:
            raise ValueError("Unknown FCI endpoint")
        a, b = edge.get_endpoint1().value, edge.get_endpoint2().value
        if (min(x, y), max(x, y)) not in expected or (
            matrix[x][y],
            matrix[y][x],
        ) != (a, b):
            raise ValueError("Conflicting edge list")
        expected.remove((min(x, y), max(x, y)))
        props = tuple(prop.name for prop in edge.properties)
        if {a, b} == {-1, 1}:
            if (
                len(props) != 2
                or props[0] not in ("dd", "pd")
                or props[1] not in ("nl", "pl")
            ):
                raise ValueError("Invalid directed edge properties")
        elif props:
            raise ValueError("Unexpected properties")
        results.append((x, y, a, b, props))
    if expected:
        raise ValueError("Incomplete edge list")
    return tuple(results)


def fit_static(rows: Rows, design: StaticDesign) -> Static:
    """Fit one admitted static design and preserve native endpoint pairs.

    Require faithful acyclic Gaussian data, independent rows and no selection.
    PC and GES additionally need sufficiency. The PC exhaustive Fisher-Z table
    serves differential replay only, separate from actual search witnesses.
    FCI has no public separator table. Worker colors are unverified metadata.
    """
    design = StaticDesign.model_validate(design)
    width = len(design.columns)
    data = _data(rows, width)
    if design.method == "pc":
        result = _pc(data)
        return Static(
            design,
            read_endpoints(result.G.graph.tolist(), width, circles=False),
            read_separators(result.sepset.tolist(), width),
            (),
            _table(data, width),
        )
    if design.method == "ges":
        provider = import_module("causallearn.search.ScoreBased.GES")
        if not isinstance(provider, _Ges):
            raise ValueError("Unavailable GES")
        record = provider.ges(
            data, score_func="local_score_BIC", lambda_value=0.5
        )
        score = TypeAdapter(FiniteFloat).validate_python(
            record["score"], strict=True
        )
        matrix = read_endpoints(
            record["G"].graph.tolist(), width, circles=False
        )
        return Static(design, matrix, None, (), (), bic_score=score)
    module = import_module("causallearn.search.ConstraintBased.FCI")
    if not isinstance(module, _Fci):
        raise ValueError("Unsupported algorithm")
    graph, edges = module.fci(
        data,
        independence_test_method="fisherz",
        alpha=0.01,
        depth=-1,
        max_path_length=-1,
        show_progress=False,
    )
    matrix = read_endpoints(graph.graph.tolist(), width, circles=True)
    return Static(design, matrix, None, read_edges(edges, matrix), ())
