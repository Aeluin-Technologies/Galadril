"""Paired static discovery evaluation."""

from collections.abc import Callable
from dataclasses import dataclass
from importlib import import_module
from itertools import combinations
from time import perf_counter_ns
from typing import Protocol, TypedDict, runtime_checkable
from warnings import catch_warnings, simplefilter

import numpy as np
from amarth.discovery.constraint import (
    Data,
    Matrix,
    Method,
    Rows,
    StaticDesign,
    fit_static,
)
from pydantic import TypeAdapter, ValidationError

METHODS: tuple[Method, ...] = ("pc", "fci", "ges")
PAIRS = tuple(combinations(range(4), 2))


@dataclass(frozen=True)
class Counts:
    """Confusion counts in positive, extra, missing order."""

    tp: int
    fp: int
    fn: int

    def f1(self) -> float | None:
        """Leave completely uninformative targets undefined."""
        denominator = 2 * self.tp + self.fp + self.fn
        return 2 * self.tp / denominator if denominator else None


@dataclass(frozen=True)
class Score:
    """One native graph compared to its hand-derived equivalence class."""

    skeleton: Counts
    marks: Counts
    unsupported: int
    shd: int


def truth(case: int, method: Method) -> Matrix:
    """Return compelled endpoints without selecting a member DAG."""
    outer = 2 if method == "fci" else -1
    if case in (1, 2):
        return ((0, outer, 0, 0), (1, 0, 1, -1), (0, outer, 0, 0), (0, 1, 0, 0))
    if case == 3:
        return tuple(
            tuple(outer if abs(i - j) == 1 else 0 for j in range(4))
            for i in range(4)
        )
    if case == 4 and method == "fci":
        return ((0, 2, 0, 0), (1, 0, 1, 0), (0, 1, 0, 1), (0, 0, 2, 0))
    raise ValueError("No accuracy target for this profile")


def _counts[T](expected: set[T], actual: set[T]) -> Counts:
    return Counts(
        len(expected & actual), len(actual - expected), len(expected - actual)
    )


def _adjacent(matrix: Matrix) -> set[tuple[int, int]]:
    return {(i, j) for i, j in PAIRS if matrix[i][j]}


def _definite(method: Method, matrix: Matrix, i: int, j: int) -> bool:
    mark = matrix[i][j]
    return mark in (-1, 1) and not (
        method != "fci" and mark == matrix[j][i] == -1
    )


def measure(method: Method, expected: Matrix, actual: Matrix | None) -> Score:
    """Keep ambiguous targets outside mark accuracy even when resolved."""
    graph = actual if actual is not None else ((0,) * 4,) * 4
    reference: set[tuple[int, int, int]] = set()
    observed: set[tuple[int, int, int]] = set()
    unsupported = 0
    shd = 0
    for a, b in PAIRS:
        shd += int(
            (expected[a][b], expected[b][a]) != (graph[a][b], graph[b][a])
        )
        for i, j in ((a, b), (b, a)):
            compelled = _definite(method, expected, i, j)
            if compelled:
                reference.add((i, j, expected[i][j]))
            if _definite(method, graph, i, j):
                if not compelled and expected[i][j]:
                    unsupported += 1
                else:
                    observed.add((i, j, graph[i][j]))
    return Score(
        _counts(_adjacent(expected), _adjacent(graph)),
        _counts(reference, observed),
        unsupported,
        shd,
    )


def _sample(case: int, seed: np.random.SeedSequence) -> Data:
    data = np.random.default_rng(seed).standard_normal(
        (2048, 5 if case == 4 else 4)
    )
    # Keep writable views. Later equations use the updated parent values.
    x = data[:, 0]
    y = data[:, 1]
    z = data[:, 2]
    w = data[:, 3]
    if case == 3:
        y += 0.8 * x
        z += 0.8 * y
        w += 0.8 * z
    elif case == 4:
        y += 0.8 * x - 0.8 * data[:, 4]
        z += 0.8 * w + 0.8 * data[:, 4]
    else:
        slope = 0.2 if case == 2 else 0.8
        y += slope * (x**2 if case == 5 else x) - slope * z
        w += slope * y
    return np.ascontiguousarray(data[y > 0, :4] if case == 6 else data[:, :4])


class _Array(Protocol):
    def tolist(self) -> object: ...


class _Graph(Protocol):
    @property
    def graph(self) -> _Array: ...


class _Search(Protocol):
    @property
    def G(self) -> _Graph: ...


@runtime_checkable
class _PC(Protocol):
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
    ) -> _Search: ...


@runtime_checkable
class _FCI(Protocol):
    def fci(
        self,
        data: Data,
        *,
        independence_test_method: str,
        alpha: float,
        depth: int,
        max_path_length: int,
        show_progress: bool,
    ) -> tuple[_Graph, object]: ...


class _SearchRecord(TypedDict):
    G: _Graph


@runtime_checkable
class _GES(Protocol):
    def ges(
        self, data: Data, *, score_func: str, lambda_value: float
    ) -> _SearchRecord: ...


def _official(method: Method, data: Data) -> Matrix:
    """Call upstream directly, without using the adapter's option or result mapping."""
    if method == "pc":
        pc = import_module("causallearn.search.ConstraintBased.PC")
        if not isinstance(pc, _PC):
            raise ImportError("PC")
        graph = pc.pc(
            data,
            alpha=0.01,
            indep_test="fisherz",
            stable=True,
            uc_rule=0,
            uc_priority=2,
            show_progress=False,
        ).G
    elif method == "fci":
        fci = import_module("causallearn.search.ConstraintBased.FCI")
        if not isinstance(fci, _FCI):
            raise ImportError("FCI")
        graph, _ = fci.fci(
            data,
            independence_test_method="fisherz",
            alpha=0.01,
            depth=-1,
            max_path_length=-1,
            show_progress=False,
        )
    else:
        ges = import_module("causallearn.search.ScoreBased.GES")
        if not isinstance(ges, _GES):
            raise ImportError("GES")
        graph = ges.ges(data, score_func="local_score_BIC", lambda_value=0.5)[
            "G"
        ]
    native = TypeAdapter(list[list[int]]).validate_python(
        graph.graph.tolist(), strict=True
    )
    return tuple(tuple(row) for row in native)


official = _official


@dataclass(frozen=True)
class Trial:
    """Raw paired replay plus independent target and density control."""

    case: int
    split: int
    repetition: int
    method: Method
    units: int
    status: str
    adapter_status: str
    reference_status: str
    actual: Matrix | None
    reference: Matrix | None
    score: Score | None
    control: Counts | None
    elapsed_ns: int
    warnings: tuple[str, ...]


def eligible(case: int, method: Method) -> bool:
    """Derive the scoring domain from the frozen design, never from outputs."""
    if case not in range(1, 7) or method not in METHODS:
        raise ValueError("Unknown panel profile")
    return case < 4 or (case == 4 and method == "fci")


@dataclass(frozen=True)
class _Call:
    status: str = "skipped"
    matrix: Matrix | None = None


def _attempt(search: Callable[[], Matrix], *, adapter: bool) -> _Call:
    try:
        return _Call("ok", search())
    except Exception as error:
        # Keep each outcome even when the companion provider fails. Only
        # input covariance checks constitute a scientific data refusal.
        if (
            adapter
            and type(error) is ValueError
            and error.args
            in (
                ("Singular covariance",),
                ("Unstable covariance",),
                ("Nonfinite covariance",),
            )
        ):
            return _Call(f"abstained: {error}")
        return _Call(f"failed: {error!r}")


def _expected_refusal(case: int, error: ValidationError) -> bool:
    reason = (
        "PC and GES require causal sufficiency"
        if case == 4
        else "Unsupported static design"
    )
    issues = error.errors(
        include_input=False, include_context=False, include_url=False
    )
    return (
        len(issues) == 1
        and issues[0]["loc"] == ()
        and issues[0]["type"] == "value_error"
        and issues[0]["msg"] == f"Value error, {reason}"
    )


def _replay(
    case: int, method: Method, data: Data, rows: Rows
) -> tuple[str, _Call, _Call]:
    excluded = not eligible(case, method)
    try:
        design = StaticDesign(
            method=method,
            columns=("X", "Y", "Z", "W"),
            independent_sampling_units=True,
            acyclic=True,
            faithful=True,
            linear_gaussian=case != 5,
            selection_free=case != 6,
            causal_sufficiency=case != 4,
        )
    except ValidationError as error:
        status = (
            "refused"
            if excluded and _expected_refusal(case, error)
            else "unexpected_refusal"
        )
        return status, _Call(), _Call()
    if excluded:
        return "admitted", _Call(), _Call()
    reference = _attempt(lambda: _official(method, data.copy()), adapter=False)
    adapter = _attempt(lambda: fit_static(rows, design).matrix, adapter=True)
    if reference.matrix is None or adapter.status.startswith("failed:"):
        status = "failed"
    elif adapter.matrix is None:
        status = "abstained"
    else:
        status = "matched" if reference.matrix == adapter.matrix else "mismatch"
    return status, adapter, reference


def evaluate(case: int, split: int, repetition: int) -> tuple[Trial, ...]:
    """Pair all providers on an identical sample and one density permutation."""
    seed = np.random.SeedSequence((20261226, 1, case, split, repetition))
    data = _sample(case, seed)
    rows = TypeAdapter(Rows).validate_python(data.tolist())
    order = np.random.default_rng(seed.spawn(1)[0]).permutation(len(PAIRS))
    trials: list[Trial] = []
    for method in METHODS:
        start = perf_counter_ns()
        with catch_warnings(record=True) as events:
            simplefilter("always")
            try:
                status, adapter, reference = _replay(case, method, data, rows)
            except Exception as error:
                # One failed search must not erase the other paired outcomes.
                status, adapter, reference = (
                    f"failed: {error!r}",
                    _Call(),
                    _Call(),
                )
        elapsed = perf_counter_ns() - start
        score = None
        control = None
        if eligible(case, method):
            expected = truth(case, method)
            score = measure(method, expected, adapter.matrix)
            size = score.skeleton.tp + score.skeleton.fp
            control = _counts(
                _adjacent(expected),
                {PAIRS[int(order.item(k))] for k in range(size)},
            )
        trials.append(
            Trial(
                case,
                split,
                repetition,
                method,
                len(rows),
                status,
                adapter.status,
                reference.status,
                adapter.matrix,
                reference.matrix,
                score,
                control,
                elapsed,
                tuple(str(event.message) for event in events),
            )
        )
    return tuple(trials)
