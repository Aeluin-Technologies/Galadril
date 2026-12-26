"""Exploratory timestamp interpretation. Keep every original gold in denominators."""

import hashlib
import mmap
import re
from datetime import datetime
from pathlib import Path
from statistics import mean

from measure import History, metric, payload, worker


def main() -> None:
    with Path("grader/longmemeval_s_cleaned.json").open("rb") as f:
        corpus = mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ)
    if (
        hashlib.sha256(corpus).hexdigest()
        != "d6f21ea9d60a0d56f34a05b609c79c88a451d2ae03597821ea3d5a9678c3a442"
    ):
        raise RuntimeError("Bad digest")
    scores: dict[str, list[list[float]]] = {"sorted": [], "asof": []}
    count = 0
    for offset in re.finditer(rb"\n    \{", corpus):
        start = offset.start()
        h = History.model_validate_json(
            corpus[start : corpus.find(b"\n    }", start) + 6]
        )
        dates = [
            datetime.strptime(d, "%Y/%m/%d (%a) %H:%M")
            for d in h.haystack_dates
        ]
        query_time = datetime.strptime(h.question_date, "%Y/%m/%d (%a) %H:%M")
        indices = sorted(range(len(dates)), key=dates.__getitem__)
        gold = {
            i
            for i, k in enumerate(h.haystack_session_ids)
            if k in h.answer_session_ids
        }
        for mode, order in [
            ("sorted", indices),
            ("asof", [i for i in indices if dates[i] <= query_time]),
        ]:
            staged = h.model_copy(
                update={
                    "haystack_sessions": [h.haystack_sessions[i] for i in order]
                }
            )
            result = worker(payload(staged)) if order else b"\n" * 5
            rows = [
                [order[int(v)] for v in line.split()]
                for line in result.splitlines()
            ]
            if len(rows) != 5 or any(
                len(set(r)) != len(r) or len(r) > 5 for r in rows
            ):
                raise RuntimeError("Failed worker")
            if not h.question_id.endswith("_abs"):
                scores[mode].append([metric(r, gold)[0] for r in rows])
        count += 1
        if count % 100 == 0:
            print("paired", count, flush=True)
    for mode, records in scores.items():
        print(
            mode,
            len(records),
            "latest, bm25, proxy, seed, walk Recall@5",
            *(round(mean(col), 6) for col in zip(*records, strict=True)),
        )


if __name__ == "__main__":
    main()
