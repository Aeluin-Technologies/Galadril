"""Paired, symbolic ID and IDC comparisons. No formula or effect is certified."""

import sys
from collections.abc import Callable, Iterable, Sequence
from hashlib import sha256
from itertools import combinations
from resource import RUSAGE_SELF, getrusage
from time import perf_counter_ns
from typing import Protocol, runtime_checkable

from science.amarth_inference.audit.panel import (
    Key,
    Record,
    cases,
    decode,
    provider,
)
from science.evidence import publish

_NATIVE = "c43bd0cf796eae49a5c06aeb78fe69d61ee36457a56e8414d6c486491a68c558"
_FAILED = "622c93f00a5d7ff3fe9859dce7571870b29458dbd026389757cdc47022b18a56"
Decision = Callable[[Key], bool]


def panels(raw: str) -> list[dict[Key, Record]]:
    """Bind all six passes to the timing-free transcript before comparison."""
    lines = raw.splitlines()
    if len(lines) != 6 * 768:
        raise ValueError("incomplete comparison")
    result: list[dict[Key, Record]] = []
    digest = sha256()
    for start in range(0, len(lines), 768):
        panel = decode("\n".join(lines[start : start + 768]))
        for (mask, x, y, c), (verdict, _, _) in panel.items():
            row = f"{mask} {x} {y} {int(c)} {int(verdict)}\n"
            digest.update(row.encode("ascii"))
        result.append(panel)
    if digest.hexdigest() != _NATIVE:
        raise ValueError("unrecognized replay")
    return result


@runtime_checkable
class _Layer(Protocol):
    def nodes(self) -> Iterable[object]: ...
    def edges(self) -> Iterable[tuple[object, object]]: ...


@runtime_checkable
class _Mixed(Protocol):
    directed: _Layer
    undirected: _Layer


@runtime_checkable
class _Graph(Protocol):
    def remove_in_edges(self, treatment: set[object], /) -> object: ...
    def remove_out_edges(self, condition: object, /) -> object: ...


def check_projection(
    graph: object,
    nodes: Sequence[object],
    directed: Sequence[tuple[object, object]],
    bidirected: Sequence[tuple[object, object]],
) -> None:
    """Check both node inventories and each edge family, preserving bows."""
    if not isinstance(graph, _Mixed):
        raise TypeError("expected separate graph layers")
    if (
        set(graph.directed.nodes()) != set(nodes)
        or set(graph.undirected.nodes()) != set(nodes)
        or set(graph.directed.edges()) != set(directed)
        or {frozenset(e) for e in graph.undirected.edges()}
        != {frozenset(e) for e in bidirected}
    ):
        raise ValueError("lossy graph transformation")


def _y0(retained: bool) -> Decision:
    """Use y0's own search. Probe the two graph transforms independently."""
    dsl, constructor, api = provider(retain_vertices=retained)
    nodes = tuple(dsl.Variable(name) for name in "ABC")
    pairs = tuple(combinations(nodes, 2))

    def identify(key: Key) -> bool:
        mask, a, y, conditional = key
        x, target, z = nodes[a], nodes[y], nodes[3 - a - y]
        directed = [p for i, p in enumerate(pairs) if mask & (1 << i)]
        bidirected = [p for i, p in enumerate(pairs) if mask & (8 << i)]
        graph = constructor.from_edges(
            nodes=list(nodes),
            directed=directed.copy(),
            undirected=bidirected.copy(),
        )
        check_projection(graph, nodes, directed, bidirected)
        lost = False
        if conditional:
            if not isinstance(graph, _Graph):
                raise TypeError("incomplete graph API")
            incoming = graph.remove_in_edges({x})
            if not isinstance(incoming, _Graph) or not isinstance(
                incoming, _Mixed
            ):
                raise TypeError("missing intervention graph")
            lost = set(incoming.directed.nodes()) != set(nodes)
            if retained or not lost:
                arcs = [p for p in directed if p[1] != x]
                bows = [p for p in bidirected if x not in p]
                check_projection(incoming, nodes, arcs, bows)
                check_projection(
                    incoming.remove_out_edges(z),
                    nodes,
                    [p for p in arcs if p[0] != z],
                    bows,
                )
            check_projection(graph, nodes, directed, bidirected)
        try:
            result = api.identify_outcomes(
                graph, {x}, {target}, {z} if conditional else None
            )
        except KeyError:
            if retained or not lost:
                raise ValueError(
                    "unexpected provider failure without vertex loss"
                ) from None
            raise
        if lost:
            raise ValueError(
                "provider answered a query after a vertex disappeared"
            )
        if result is not None and not isinstance(result, dsl.Expression):
            raise TypeError("invalid y0 response")
        return result is not None

    return identify


def _ananke(key: Key) -> bool:
    from science.amarth_inference.audit.ananke_reference import identify

    mask, treatment, outcome, conditional = key
    if conditional:
        raise ValueError("Ananke covers marginal ID only")
    return identify(mask, treatment, outcome)


def summarize(
    rows: Sequence[tuple[bool, bool | None]],
) -> tuple[int, int, int, int]:
    """Report agreed positives, agreed negatives, conflicts and missing answers."""
    positive = sum(a and b is True for a, b in rows)
    negative = sum(not a and b is False for a, b in rows)
    errors = sum(b is None for _, b in rows)
    return positive, negative, len(rows) - positive - negative - errors, errors


def run(raw: str, mode: str) -> None:
    """Keep ordered decisions, including failures, for the entire frozen domain."""
    batches = panels(raw)
    if mode not in {"ananke", "y0_vertices", "y0_loss"}:
        raise ValueError("unregistered reference")
    started = perf_counter_ns()
    reference = _ananke if mode == "ananke" else _y0(mode == "y0_vertices")
    ledger = [
        "trial\tmask\tx\ty\tconditional\tnative\treference\tsearch_ns\tcheck_ns\tadapter_ns"
    ]
    failed = False
    for trial, native in enumerate(batches):
        missing: list[tuple[Key, str]] = []
        rows: dict[bool, list[tuple[bool, bool | None]]] = {False: []}
        if mode != "ananke":
            rows[True] = []
        for key in cases():
            mask, x, y, conditional = key
            if conditional not in rows:
                continue
            decision, search, check = native[key]
            start = perf_counter_ns()
            try:
                reply = reference(key)
                if type(reply) is not bool:
                    raise TypeError("invalid answer")
                observed = str(int(reply))
            except (
                KeyError,
                ValueError,
                TypeError,
                NotImplementedError,
            ) as error:
                reply = None
                observed = type(error).__name__
                missing.append((key, observed))
            elapsed = perf_counter_ns() - start
            rows[conditional].append((decision, reply))
            ledger.append(
                f"{trial}\t{mask}\t{x}\t{y}\t{int(conditional)}\t{int(decision)}\t{observed}\t{search}\t{check}\t{elapsed}"
            )
        for conditional, values in rows.items():
            yes, no, conflicts, errors = summarize(values)
            print(
                mode,
                trial,
                "IDC" if conditional else "ID",
                yes,
                no,
                conflicts,
                errors,
            )
            failed |= len(values) != 384 or conflicts != 0
        if mode == "y0_loss":
            digest = sha256(repr(missing).encode()).hexdigest()
            print("historical_failures", len(missing), digest)
            failed |= len(missing) != 88 or digest != _FAILED
        else:
            failed |= bool(missing)
    publish("decisions.tsv", ("\n".join(ledger) + "\n").encode("ascii"))
    print(
        "comparison_ns",
        perf_counter_ns() - started,
        "maxrss_kib",
        getrusage(RUSAGE_SELF).ru_maxrss,
    )
    if failed:
        raise ValueError("incomplete or conflicting provider comparison")


if __name__ == "__main__":
    run(sys.stdin.read(196609), sys.argv[1])
