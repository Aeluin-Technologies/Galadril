"""Isolated decision-only differential. No graph input from outside the fixture."""

import sys
from collections.abc import Callable, Iterator
from hashlib import sha256
from importlib import import_module
from importlib.metadata import distribution
from itertools import combinations, permutations
from pathlib import Path
from statistics import median
from time import perf_counter_ns
from typing import Protocol, runtime_checkable

# Share this ordered protocol with the CPython 3.11 Ananke environment.
Key = tuple[int, int, int, bool]
Record = tuple[bool, int, int]
Observer = Callable[[int, Key, Record, str, int], None]


def cases() -> Iterator[Key]:
    """Freeze three ordered nodes, three forward edges and three possible bows."""
    for mask in range(64):
        for a, y in permutations(range(3), 2):
            for conditional in (False, True):
                yield mask, a, y, conditional


def decode(raw: str) -> dict[Key, Record]:
    """Accept only the complete ordered transcript from the replay driver."""
    records: dict[Key, Record] = {}
    for key, line in zip(cases(), raw.splitlines(), strict=True):
        mask, a, y, c, decision, search, check = map(int, line.split())
        if (
            (mask, a, y, c) != key
            or decision not in (0, 1)
            or min(search, check) < 0
        ):
            raise ValueError("invalid native result")
        records[key] = bool(decision), search, check
    return records


@runtime_checkable
class _DSL(Protocol):
    def Variable(self, name: str, /) -> object: ...

    Expression: type[object]


@runtime_checkable
class _Constructor(Protocol):
    def from_edges(
        self,
        *,
        nodes: list[object],
        directed: list[tuple[object, object]],
        undirected: list[tuple[object, object]],
    ) -> object: ...


@runtime_checkable
class _Graphs(Protocol):
    NxMixedGraph: object


@runtime_checkable
class _API(Protocol):
    def identify_outcomes(
        self,
        graph: object,
        treatments: set[object],
        outcomes: set[object],
        conditions: set[object] | None,
        /,
    ) -> object: ...


def provider(
    *, retain_vertices: bool = False
) -> tuple[_DSL, _Constructor, _API]:
    """Check isolated distribution roots and the actual search modules."""
    dist = distribution("y0")
    if dist.version != "0.2.11":
        raise RuntimeError("unqualified y0")
    for name, digest in {
        "graph": (
            "67275ff6139c5f67d305e4adbdaed67846a44e27aa2102868df5d3484923f0a7"
            if retain_vertices
            else "99d3d6f339765ca545b942fa62e144a184df32328428a3a80f2fa57166bcbf31"
        ),
        "dsl": "51d4026d9a855953d92ea85b10ca611b4fa2922698a145df9678eb59003b6e85",
        "algorithm.identify.api": "ad107d01a61c9ba1df2c71ca8e128851c6f3b1fee3f9377d5159c34d6b0e50c4",
        "algorithm.identify.id_std": "734e359cfa1e6ccb7113844a3efb97c5eb8d6baf6c316f65b9fc6c1711d3c681",
        "algorithm.identify.id_c": "e3de2d8723765d54a45255538744460f27fb260ab27370357242982f13338fc6",
    }.items():
        source = Path(
            str(dist.locate_file("y0/" + name.replace(".", "/") + ".py"))
        ).resolve()
        if (
            not source.is_relative_to(Path(sys.prefix).resolve())
            or sha256(source.read_bytes()).hexdigest() != digest
        ):
            raise RuntimeError("source mismatch")
        if import_module("y0." + name).__file__ != str(source):
            raise RuntimeError("module shadowed")
    dsl = import_module("y0.dsl")
    graphs = import_module("y0.graph")
    api = import_module("y0.algorithm.identify.api")
    if (
        not isinstance(dsl, _DSL)
        or not isinstance(graphs, _Graphs)
        or not isinstance(graphs.NxMixedGraph, _Constructor)
        or not isinstance(api, _API)
    ):
        raise TypeError("incompatible identification API")
    return dsl, graphs.NxMixedGraph, api


def measure(raw: str, observe: Observer | None = None) -> None:
    """Compare native replayed outcomes and symbolic existence. Fail on any delta."""
    lines = raw.splitlines()
    if len(lines) != 6 * 768:
        raise ValueError("require six full panels")
    blocked = 0
    start = perf_counter_ns()
    dsl, constructor, api = provider()
    print("provider_setup_ns", perf_counter_ns() - start)
    nodes = [dsl.Variable(name) for name in "ABC"]
    pairs = list(combinations(nodes, 2))
    for trial in range(6):
        native = decode("\n".join(lines[trial * 768 : (trial + 1) * 768]))
        failed_keys: set[Key] = set()
        timings: dict[bool, list[int]] = {False: [], True: []}
        setup = 0
        positives = 0
        failures: list[tuple[Key, str]] = []
        for key in cases():
            mask, a, y, conditional = key
            start = perf_counter_ns()
            graph = constructor.from_edges(
                nodes=nodes,
                directed=[p for i, p in enumerate(pairs) if mask & (1 << i)],
                undirected=[p for i, p in enumerate(pairs) if mask & (8 << i)],
            )
            treatment = {nodes[a]}
            outcome = {nodes[y]}
            event = {nodes[3 - a - y]} if conditional else None
            prepared = perf_counter_ns() - start
            setup += prepared
            start = perf_counter_ns()
            try:
                result = api.identify_outcomes(graph, treatment, outcome, event)
            except (
                KeyError,
                ValueError,
                TypeError,
                NotImplementedError,
            ) as error:
                if observe is not None:
                    observe(
                        trial,
                        key,
                        native[key],
                        type(error).__name__,
                        prepared + perf_counter_ns() - start,
                    )
                failures.append((key, type(error).__name__))
                failed_keys.add(key)
                continue
            timings[conditional].append(perf_counter_ns() - start)
            if result is not None and not isinstance(result, dsl.Expression):
                raise TypeError("unsupported y0 result")
            if observe is not None:
                observe(
                    trial,
                    key,
                    native[key],
                    str(int(result is not None)),
                    prepared + timings[conditional][-1],
                )
            if (result is not None) != native[key][0]:
                print("disagreement", key, native[key][0])
                positives += 1
        for c, values in timings.items():
            group = [
                entry
                for key, entry in native.items()
                if key[3] == c and key not in failed_keys
            ]
            print(
                trial,
                "IDC" if c else "ID",
                len(group),
                sum(r[0] for r in group),
                median(r[1] for r in group),
                median(r[2] for r in group),
                median(values),
                sum(values),
            )
        print("setup_ns", setup)
        if failures:
            print(
                "failures",
                len(failures),
                sha256(repr(failures).encode()).hexdigest(),
            )
            if trial == 0:
                print("failed_keys", failures)
            blocked += len(failures)
        if positives:
            raise ValueError(f"{positives} decision disagreements")
    if blocked:
        raise RuntimeError(
            f"unqualified: {blocked} failed calls across 6 panels"
        )


if __name__ == "__main__":
    measure(sys.stdin.read(196609))
