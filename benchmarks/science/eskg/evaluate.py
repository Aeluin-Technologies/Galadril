"""One-way numeric replay of the immutable 40-question HotpotQA regression."""

from __future__ import annotations

import hashlib
import math
import re
import statistics
import subprocess
import sys
from pathlib import Path

import numpy as np
from graph_reference import HippoRAGGraphReference
from hotpot_benchmark import evaluate_hotpot, load_hotpot
from igraph import Graph
from retrieval_benchmark import cosine


def prepare(
    titles: list[str], texts: list[str], order: list[int]
) -> tuple[str, list[float]]:
    """Construct symmetric full-title mentions using no question annotations."""
    edges: list[tuple[int, int]] = []
    for i, title in enumerate(titles):
        pattern = re.compile(
            r"(?<!\w)" + re.escape(title.casefold()) + r"(?!\w)"
        )
        for j, text in enumerate(texts):
            if i != j and pattern.search(text.casefold()):
                edges.append((j, i))
    graph = Graph(n=10, edges=edges)
    graph.es["weight"] = [1.0] * len(edges)
    control = HippoRAGGraphReference()
    control.graph = graph
    control.node_name_to_vertex_idx = {str(i): i for i in range(10)}
    control.passage_node_idxs = list(range(10))
    reset = np.array([1.0 / (2 + order.index(i)) for i in range(10)])
    ids, scores = control.run_ppr(reset, damping=0.85)
    args = [*order, len(edges), *(i for pair in edges for i in pair)]
    return " ".join(map(str, args)), [float(x) for x in scores[ids.argsort()]]


def run() -> None:
    """Compare native scores to frozen upstream code and then score labeled supports."""
    path = Path(sys.argv[1]) / "tests/e2e/fixtures/hotpotqa.json"
    assert (
        hashlib.sha256(path.read_bytes()).hexdigest()
        == "1e71dd727afbc15e0ad54dd2218f81a78847edc07129105206a3e631f5339cdd"
    )
    data = load_hotpot()
    assert len(data.questions) == 40
    requests: list[str] = []
    expected: list[list[float]] = []
    for item in data.questions:
        texts = item.texts()
        titles = sorted(texts)
        query = data.vector(item.question, True)
        order = sorted(
            range(10),
            key=lambda i: -cosine(query, data.vector(texts[titles[i]])),
        )
        line, scores = prepare(titles, [texts[t] for t in titles], order)
        requests.append(line)
        expected.append(scores)
    payload = "\n".join(requests) + "\n"
    print("numeric input SHA256", hashlib.sha256(payload.encode()).hexdigest())
    print(
        "mention pairs",
        sum(int(x.split()[10]) for x in requests),
        "nonempty graphs",
        sum(int(x.split()[10]) > 0 for x in requests),
    )

    def replay() -> str:
        return subprocess.run(
            ["./probe"],
            input=payload,
            text=True,
            capture_output=True,
            check=True,
            timeout=60,
        ).stdout

    raw = replay()
    assert raw == replay()
    actual = [[float(x) for x in line.split()] for line in raw.splitlines()]
    assert len(actual) == 40 and all(
        len(row) == 10 and all(math.isfinite(x) for x in row) for row in actual
    )
    error = max(
        abs(a - b)
        for lhs, rhs in zip(actual, expected, strict=True)
        for a, b in zip(lhs, rhs, strict=True)
    )
    print("max absolute difference from extracted PRPACK", error)
    assert error <= 2e-11
    baseline = evaluate_hotpot(data)
    print("baseline recall@5", baseline["recall_at_5"])
    print("baseline joint@5", baseline["both_supports_at_5"])
    outcomes: list[tuple[str, float, float, float, float, float]] = []
    for item, row, ref in zip(data.questions, actual, expected, strict=True):
        titles = sorted(item.context)
        order = sorted(range(10), key=lambda i: -row[i])
        assert order == sorted(range(10), key=lambda i: -ref[i])
        ranks = [titles[i] for i in order]
        support = {title for title, _ in item.supporting_facts}
        assert len(support) == 2
        hits = [i + 1 for i, t in enumerate(ranks) if t in support]
        recall = len(set(ranks[:5]) & support) / 2
        base = len(set(baseline["results"][item.id]["semantic"]) & support) / 2
        ndcg = sum(1 / math.log2(i + 1) for i in hits if i <= 5) / (
            1 + 1 / math.log2(3)
        )
        outcomes.append(
            (
                item.kind,
                recall,
                float(recall == 1),
                1 / min(hits),
                ndcg,
                recall - base,
            )
        )
    for group in ("all", "bridge", "comparison"):
        rows = [r for r in outcomes if group == "all" or r[0] == group]
        print(
            group,
            len(rows),
            "recall@5 joint@5 MRR nDCG@5 delta_dense",
            *(
                round(statistics.mean(r[i] for r in rows), 6)
                for i in range(1, 6)
            ),
            "better/equal/worse",
            sum(r[5] > 0 for r in rows),
            sum(r[5] == 0 for r in rows),
            sum(r[5] < 0 for r in rows),
        )


if __name__ == "__main__":
    run()
