"""Check blind clock commitments and release paired aggregate diagnostics."""

import json
from hashlib import sha256
from pathlib import Path

from science.causal_memory.delivery import read_flat, read_journal
from science.causrca_eval import expert_edges
from science.causrca_eval.advice_graph import promote
from science.causrca_eval.checks import Graph
from science.causrca_eval.clock_score import contrast, support_counts
from science.causrca_eval.clock_view import Pair, commitment, decisions
from science.causrca_eval.runner import SYSTEMS
from science.causrca_eval.triage_plan import read
from science.causrca_eval.triage_replay import Panel, Summary, replay
from science.causrca_eval.triage_score import Ranking
from science.causrca_eval.triage_train import Case
from science.evidence import publish

_PLAN = "84f200495b8f6bf878b041bc65bb37f473469fd86558d1fe847d5e923641e7c4"
_SCORE = "dc4d54dcbe7e6f57dcb9b64896aee76b039147ec99ba686f7a453e98a197d689"


def _graph(case: Case, order: Ranking, graph: Graph) -> Ranking:
    flat = promote(order, case.current.alarms, graph, read_flat)
    if flat != promote(order, case.current.alarms, graph, read_journal):
        raise ValueError("Different graph transfers")
    return flat


def _panel(
    panel: Panel, pairs: tuple[Pair, ...], graph: Graph
) -> dict[str, object]:
    for case, pair in zip(panel.cases, pairs, strict=True):
        if (
            case.current.digest != pair.source
            or case.current.ranking != pair.support.initial
        ):
            raise ValueError("Unexpected autonomous diagnosis")
    initial = tuple(c.current.ranking for c in panel.cases)
    advised = tuple(c.graph for c in panel.cases)
    ranked = dict(
        initial=initial,
        graph=advised,
        official=tuple(c.official for c in panel.cases),
    )
    for key, orders in (
        ("worker", tuple(p.second for p in pairs)),
        ("stable", tuple(p.stable for p in pairs)),
        ("tail", tuple(p.tail for p in pairs)),
    ):
        ranked[key] = orders
        ranked["graph_" + key] = tuple(
            _graph(c, order, graph)
            for c, order in zip(panel.cases, orders, strict=True)
        )
    result: dict[str, object] = {}
    for group in ("all", *SYSTEMS):
        ids = tuple(
            i
            for i, c in enumerate(panel.cases)
            if group in ("all", c.key.system)
        )
        labels = tuple(panel.labels[i] for i in ids)
        support = support_counts(tuple(pairs[i] for i in ids), labels)
        arms: dict[str, Summary] = {}
        for arm, order in ranked.items():
            baseline = advised if arm.startswith("graph_") else initial
            arms[arm] = contrast(
                labels,
                tuple(baseline[i] for i in ids),
                tuple(order[i] for i in ids),
            )
        if arms["tail"]["ap_down"] != "0":
            raise ArithmeticError("Append-only control lost precision")
        result[group] = dict(n=len(ids), support=support, arms=arms)
    return result


def main() -> None:
    """Verify both workers and the previous study before grading any contrast."""
    root = Path("benchmarks/science/pilot/replay")
    pairs = decisions(root)
    sealed = read(root / "clock.sha256")
    if commitment(pairs) != sealed:
        raise ValueError("Unbound pre-alarm decisions")
    scores, panels = replay({"flat": [], "journal": []}, expected_plan=_PLAN)
    if sha256(scores).hexdigest() != _SCORE:
        raise ValueError("Historical score mismatch")
    source = (root / "machine.zip").resolve(strict=True)
    graph = tuple((e.source, e.target) for e in expert_edges(source, "full"))
    release = dict(
        plans_sha256=_PLAN,
        scores_sha256=_SCORE,
        views_sha256=sealed.decode("ascii"),
        validation=_panel(panels["validation"], pairs[:14], graph),
        test=_panel(panels["test"], pairs[14:], graph),
    )
    publish("clock.json", json.dumps(release, sort_keys=True).encode())


if __name__ == "__main__":
    main()
