"""Pinned Ananke reference for the frozen marginal ID panels.

Run inside the dedicated hash-locked CPython 3.11 environment. This adapter
does not estimate effects, check formulas, answer IDC or grant publication.
"""

import sys
from collections.abc import Mapping
from functools import cache
from hashlib import sha256
from importlib import import_module
from importlib.metadata import distribution
from importlib.util import find_spec
from itertools import combinations
from pathlib import Path
from typing import Protocol, runtime_checkable

_NODES = ("A", "B", "C")
_PAIRS: tuple[tuple[str, str], ...] = tuple(combinations(_NODES, 2))
# Wheel SHA-256 93953b521738117691ddf52e05d72f77b0c5b8f5636486a4481aa1f0db617618.
# Hash the sorted UTF-8 paths, NUL delimiters and raw source digests.
_SOURCES = "ff4c133d605ff5768e0601b4e9b2c87a2ff9294ba3f370b5dde7d8c758ed3957"


@runtime_checkable
class _Graphs(Protocol):
    def ADMG(
        self,
        *,
        vertices: tuple[str, ...],
        di_edges: set[tuple[str, str]],
        bi_edges: set[tuple[str, str]],
    ) -> object: ...


@runtime_checkable
class _Identification(Protocol):
    def OneLineID(
        self, graph: object, treatments: list[str], outcomes: list[str], /
    ) -> object: ...


@runtime_checkable
class _Graph(Protocol):
    vertices: Mapping[str, object]
    fixed: object
    di_edges: object
    bi_edges: object
    ud_edges: object


@runtime_checkable
class _Query(Protocol):
    graph: object
    swig: object
    treatments: object
    outcomes: object

    def id(self) -> object: ...


def _sources() -> dict[str, Path]:
    """Check all package sources before loading the provider."""
    dist = distribution("ananke-causal")
    if dist.version != "0.5.0":
        raise RuntimeError("unqualified Ananke version")
    package = Path(str(dist.locate_file("ananke"))).resolve()
    if not package.is_relative_to(Path(sys.prefix).resolve()):
        raise RuntimeError("Ananke outside the isolated environment")
    files: dict[str, Path] = {}
    digest = sha256()
    for path in sorted(package.rglob("*.py"), key=Path.as_posix):
        if path.resolve() != path:
            raise RuntimeError("indirect Ananke source")
        relative = path.relative_to(package.parent)
        digest.update(relative.as_posix().encode("utf-8") + b"\0")
        digest.update(sha256(path.read_bytes()).digest())
        name = ".".join(relative.with_suffix("").parts)
        files[name.removesuffix(".__init__")] = path
    if len(files) != 35 or digest.hexdigest() != _SOURCES:
        raise RuntimeError("Ananke source mismatch")
    return files


@cache
def _provider() -> tuple[_Graphs, _Identification]:
    """Bind the pinned modules once in this isolated comparison process."""
    files = _sources()
    spec = find_spec("ananke")
    if spec is None or spec.origin != str(files["ananke"]):
        raise RuntimeError("shadowed Ananke package")
    graphs = import_module("ananke.graphs.admg")
    identification = import_module("ananke.identification.one_line")
    for name, module in tuple(sys.modules.items()):
        if name == "ananke" or name.startswith("ananke."):
            if name not in files or module.__file__ != str(files[name]):
                raise RuntimeError("shadowed Ananke module")
    if not isinstance(graphs, _Graphs) or not isinstance(
        identification, _Identification
    ):
        raise TypeError("incompatible Ananke API")
    return graphs, identification


def _check_graph(
    graph: object,
    directed: set[tuple[str, str]],
    bidirected: set[tuple[str, str]],
    nodes: tuple[str, ...],
    fixed: str | None = None,
) -> None:
    """Check separate edge sets so bows cannot collapse to a single mark."""
    if (
        not isinstance(graph, _Graph)
        or set(graph.vertices) != set(nodes)
        or graph.fixed != ([] if fixed is None else [fixed])
        or graph.di_edges != directed
        or graph.bi_edges != bidirected
        or graph.ud_edges != set()
    ):
        raise ValueError("Ananke changed the panel graph")


def identify(mask: int, treatment: int, outcome: int) -> bool:
    """Ask OneLineID about a marginal intervention on three observed nodes.

    Bits 0 to 2 select A→B, A→C and B→C. Bits 3 to 5 select bidirected
    edges in the same order. Axis numbers are zero-based. Provider errors
    propagate to the comparison ledger and never count as negative answers.
    """
    if (
        any(type(v) is not int for v in (mask, treatment, outcome))
        or mask not in range(64)
        or treatment not in range(3)
        or outcome not in range(3)
        or treatment == outcome
    ):
        raise ValueError("invalid marginal panel query")
    directed = {edge for i, edge in enumerate(_PAIRS) if mask & (1 << i)}
    bidirected = {edge for i, edge in enumerate(_PAIRS) if mask & (8 << i)}
    return ask(
        _NODES, directed, bidirected, _NODES[treatment], _NODES[outcome]
    )[0]


def ask(
    nodes: tuple[str, ...],
    directed: set[tuple[str, str]],
    bidirected: set[tuple[str, str]],
    x: str,
    y: str,
) -> tuple[bool, _Query]:
    """Return the checked decision and the same call's original query."""
    graphs, identification = _provider()
    graph = graphs.ADMG(
        vertices=nodes,
        di_edges=directed.copy(),
        bi_edges=bidirected.copy(),
    )
    _check_graph(graph, directed, bidirected, nodes)
    query = identification.OneLineID(graph, [x], [y])
    if (
        not isinstance(query, _Query)
        or query.graph is not graph
        or query.treatments != [x]
        or query.outcomes != [y]
    ):
        raise TypeError("Ananke query mismatch")
    _check_graph(
        query.swig,
        {edge for edge in directed if edge[1] != x},
        {edge for edge in bidirected if x not in edge},
        nodes,
        fixed=x,
    )
    result = query.id()
    _check_graph(graph, directed, bidirected, nodes)
    if not isinstance(result, bool):
        raise TypeError("Ananke did not return an ID decision")
    return result, query


def prepare() -> None:
    """Authenticate and import once before starting warm-call measurements."""
    _provider()
