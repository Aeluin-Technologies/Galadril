"""Private five-node marginal comparison with independent fixing replay."""

import json
import subprocess
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from resource import RUSAGE_CHILDREN, RUSAGE_SELF, getrusage
from time import perf_counter_ns
from typing import Protocol, runtime_checkable

from science.amarth_inference import finite
from science.amarth_inference.audit import ananke_reference, panel
from science.amarth_inference.audit.differential import (
    check_projection,
    summarize,
)
from science.evidence import create, publish

_NODES = tuple("BCDXY")
_REPLAY = "benchmarks/science/amarth_inference/finite_replay"
Edge = tuple[str, str]
Trace = tuple[tuple[tuple[str, ...], tuple[str, ...]], ...]


def edges(mask: int) -> tuple[list[Edge], list[Edge]]:
    """Preserve both edge layers in the order of the finite replay axes."""
    if type(mask) is not int or mask not in range(1024):
        raise ValueError("outside the frozen panel")
    directed = {
        1: "BX",
        2: "CX",
        4: "DX",
        8: "BY",
        16: "CY",
        32: "DY",
        256: "XY",
    }
    hidden = {64: "BD", 128: "CD", 512: "XY"}
    return (
        [(a, b) for bit, (a, b) in directed.items() if mask & bit],
        [(a, b) for bit, (a, b) in hidden.items() if mask & bit],
    )


def frame(decision: bool, trace: Trace) -> bytes:
    """Keep supplied orders verbatim. Only a Boolean refusal sends zero."""
    if decision is False:
        return bytes([0])
    if decision is not True or not 1 <= len(trace) <= len(_NODES):
        raise ValueError("missing or excessive witness blocks")
    data = bytearray([len(trace)])
    for district, steps in trace:
        vertices = district + steps
        if not district or sorted(vertices) != sorted(_NODES):
            raise ValueError("invalid district complement")
        data.append(len(district))
        data.extend(_NODES.index(vertex) for vertex in vertices)
    return bytes(data)


@dataclass(frozen=True)
class _Answer:
    decision: bool
    trace: Trace = ()
    expression: str | None = None


@runtime_checkable
class _Witness(Protocol):
    fixing_orders: Mapping[tuple[str, ...], list[str]]


def _ananke(mask: int) -> _Answer:
    directed, hidden = edges(mask)
    decision, query = ananke_reference.ask(
        _NODES, set(directed), set(hidden), "X", "Y"
    )
    if not isinstance(query, _Witness):
        raise TypeError("no fixing order inventory")
    # A refusal can leave partial blocks from preceding districts.
    if any(type(steps) is not list for steps in query.fixing_orders.values()):
        raise TypeError("expected ordered fixing steps")
    blocks = tuple((d, tuple(s)) for d, s in query.fixing_orders.items())
    return _Answer(decision, blocks)


def _provider(mode: str) -> Callable[[int], _Answer]:
    if mode == "ananke_orders":
        ananke_reference.prepare()
        return _ananke
    if mode != "y0_orders":
        raise ValueError("unregistered reference")
    dsl, constructor, api = panel.provider()
    nodes = {name: dsl.Variable(name) for name in _NODES}

    def observe(mask: int) -> _Answer:
        di, bi = edges(mask)
        directed = [(nodes[a], nodes[b]) for a, b in di]
        hidden = [(nodes[a], nodes[b]) for a, b in bi]
        graph = constructor.from_edges(
            nodes=list(nodes.values()),
            directed=directed.copy(),
            undirected=hidden.copy(),
        )
        check_projection(graph, tuple(nodes.values()), directed, hidden)
        result = api.identify_outcomes(graph, {nodes["X"]}, {nodes["Y"]}, None)
        if result is None:
            return _Answer(False)
        if not isinstance(result, dsl.Expression):
            raise TypeError("invalid symbolic response")
        return _Answer(True, expression=str(result))

    return observe


def _replay(data: bytes, questions: list[finite.Expected]) -> None:
    publish("orders-input.bin", data)
    start = perf_counter_ns()
    run = subprocess.run(
        [_REPLAY, "--orders"],
        input=data,
        capture_output=True,
        timeout=120,
        check=False,
    )
    elapsed = perf_counter_ns() - start
    publish("orders-observed.tsv", run.stdout)
    publish("orders-stderr.txt", run.stderr)
    print(
        "native_process_ns",
        elapsed,
        "child_maxrss_linux_kib",
        getrusage(RUSAGE_CHILDREN).ru_maxrss,
    )
    run.check_returncode()
    rows = run.stdout.decode("ascii").splitlines()
    peak = max(
        finite.compare(question, row)
        for question, row in zip(questions, rows, strict=True)
    )
    positive = sum(q.values is not None for q in questions)
    print(
        "verified_orders",
        positive,
        "obstructions",
        len(questions) - positive,
        "maximum_error",
        peak,
    )


def run(mode: str) -> None:
    """Preserve all replies before gating decisions and exact probabilities."""
    start = perf_counter_ns()
    ask = _provider(mode)
    setup = perf_counter_ns() - start
    setup_rss = getrusage(RUSAGE_SELF).ru_maxrss
    print("provider_setup_ns", setup, "setup_maxrss_linux_kib", setup_rss)
    inputs = bytearray()
    questions: list[finite.Expected] = []
    decisions: list[tuple[bool, bool | None]] = []
    total = 0
    with create("orders.jsonl") as ledger:
        for mask, (law, question) in enumerate(finite.marginals()):
            questions.append(question)
            record: dict[str, object] = {
                "provider": mode,
                "key": question.key,
                "law": law.hex(),
                "exact": question.record().rstrip(),
            }
            reply = None
            start = perf_counter_ns()
            try:
                answer = ask(mask)
                record.update(
                    decision=answer.decision,
                    trace=answer.trace,
                    expression=answer.expression,
                )
                if mode == "ananke_orders":
                    inputs.extend(law + frame(answer.decision, answer.trace))
                reply = answer.decision
            except Exception as error:
                # A failed call stays in the denominator and blocks replay.
                record["error"] = type(error).__name__
                record["detail"] = str(error)
            elapsed = perf_counter_ns() - start
            total += elapsed
            record["adapter_ns"] = elapsed
            decisions.append((question.values is not None, reply))
            ledger.write((json.dumps(record) + "\n").encode("ascii"))
    counts = summarize(decisions)
    usage = getrusage(RUSAGE_SELF).ru_maxrss
    metrics = dict(
        provider=mode,
        positive=counts[0],
        negative=counts[1],
        conflicts=counts[2],
        errors=counts[3],
        provider_setup_ns=setup,
        setup_maxrss_linux_kib=setup_rss,
        adapter_ns=total,
        maxrss_linux_kib=usage,
    )
    publish("orders-summary.json", json.dumps(metrics).encode("ascii"))
    print(
        mode,
        "positive negative conflicts errors",
        *counts,
        "adapter_ns",
        total,
        "maxrss_linux_kib",
        usage,
    )
    if counts != (768, 256, 0, 0):
        raise ValueError("incomplete or conflicting five-node comparison")
    if mode == "ananke_orders":
        _replay(bytes(inputs), questions)


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[2] != _REPLAY:
        raise SystemExit("expected the declared finite replay tool")
    run(sys.argv[1])
