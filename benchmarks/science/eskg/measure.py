"""Grade isolated ordinal-only LongMemEval S responses. No storage of raw responses."""

import hashlib
import math
import mmap
import shutil
import statistics
import subprocess
import sys
import time
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, ValidationError


class Turn(BaseModel):
    model_config = ConfigDict(
        strict=True, extra="forbid", hide_input_in_errors=True
    )
    role: Literal["user", "assistant"]
    content: str
    has_answer: bool | None = None


class History(BaseModel):
    model_config = ConfigDict(
        strict=True, extra="forbid", hide_input_in_errors=True
    )
    question_id: str
    question_type: str
    question: str
    question_date: str
    answer: str | float | int
    answer_session_ids: list[str]
    haystack_dates: list[str]
    haystack_session_ids: list[str]
    haystack_sessions: list[list[Turn]]


def payload(h: History) -> bytes:
    """Project only turn contents and the question onto the worker wire."""
    lines = [str(len(h.haystack_sessions))]
    for turns in h.haystack_sessions:
        lines.append(" ".join(" ".join(t.content.split()) for t in turns))
    lines.append(" ".join(h.question.split()))
    return ("\n".join(lines) + "\n").encode()


def worker(data: bytes) -> bytes:
    """Launch a fresh read-restricted worker for this history."""
    binary = Path("worker").resolve(strict=True)
    source = Path("grader/longmemeval_s_cleaned.json").resolve(strict=True)
    profile = Path(__file__).with_name("worker.sb")
    sandbox = shutil.which("sandbox-exec")
    if (
        not sandbox
        or source.parent != Path("grader").resolve(strict=True)
        or source.stat().st_nlink != 1
    ):
        raise RuntimeError("Sandbox unavailable or ambiguous source")
    p = subprocess.run(
        [
            sandbox,
            "-D",
            f"GRADER={source.parent}",
            "-D",
            f"WORKER={binary}",
            "-f",
            str(profile),
            str(binary),
            str(source),
        ],
        input=data,
        close_fds=True,
        capture_output=True,
        env={"LANG": "C"},
        timeout=30,
    )
    if not p.stdout.startswith(b"DENIED\n"):
        raise RuntimeError("Worker denial check failed")
    if p.returncode:
        return b""
    return p.stdout[len(b"DENIED\n") :]


def metric(row: list[int], gold: set[int]) -> tuple[float, float, float, float]:
    """Compute recall, complete support, reciprocal rank and nDCG at five."""
    ranks = [i + 1 for i, v in enumerate(row) if v in gold]
    return (
        len(ranks) / len(gold),
        float(len(ranks) == len(gold)),
        1 / ranks[0] if ranks else 0.0,
        sum(1 / math.log2(i + 1) for i in ranks)
        / sum(1 / math.log2(i + 2) for i in range(min(5, len(gold)))),
    )


def parse_rankings(result: bytes, n: int) -> list[list[int]]:
    """Validate all five lists, retaining zero credit for worker failure."""
    if not result:
        return [[] for _ in range(5)]
    rows = [[int(x) for x in line.split()] for line in result.splitlines()]
    if len(rows) != 5 or any(
        len(set(r)) != len(r) or len(r) > 5 or any(x < 0 or x >= n for x in r)
        for r in rows
    ):
        raise ValueError("Invalid ranking")
    return rows


def main() -> None:
    """Run the pinned pilot or complete S split and emit aggregates."""
    with Path("grader/longmemeval_s_cleaned.json").open("rb") as f:
        corpus = mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ)
    if (
        hashlib.sha256(corpus).hexdigest()
        != "d6f21ea9d60a0d56f34a05b609c79c88a451d2ae03597821ea3d5a9678c3a442"
    ):
        raise RuntimeError("Dataset digest mismatch")
    offsets = [0]
    while (idx := corpus.find(b"\n    {", offsets[-1] + 1)) != -1:
        offsets.append(idx)
    if len(offsets) != 501:
        raise RuntimeError("History count")
    pilot = sorted(
        range(500),
        key=lambda i: hashlib.sha256(f"pilot-v1/{i}".encode()).digest(),
    )[:8]
    selected = list(range(500)) if sys.argv[1] == "full" else pilot
    scores: list[list[tuple[float, float, float, float]]] = []
    failures = abstentions = 0
    elapsed: list[float] = []
    digest = hashlib.sha256()
    subset: dict[int, bytes] = {}
    for i in selected:
        start = offsets[i + 1]
        end = corpus.find(b"\n    }", start) + 6
        try:
            h = History.model_validate_json(corpus[start:end])
        except ValidationError:
            raise RuntimeError("Schema mismatch") from None
        n = len(h.haystack_sessions)
        if n != len(h.haystack_dates) or n != len(h.haystack_session_ids):
            raise RuntimeError("Session alignment")
        data = payload(h)
        before = time.monotonic()
        result = worker(data)
        elapsed.append(time.monotonic() - before)
        if i in pilot:
            masked = h.model_copy(deep=True)
            masked.question_id = "opaque"
            masked.answer = "redacted"
            masked.question_type = "opaque"
            masked.haystack_session_ids = [str(k) for k in range(n)]
            masked.answer_session_ids = []
            for history in masked.haystack_sessions:
                for t in history:
                    t.has_answer = not t.has_answer
            if payload(masked) != data or worker(payload(masked)) != result:
                raise RuntimeError("Annotation invariance failed")
            subset[i] = hashlib.sha256(data + result).digest()
        if not result:
            failures += 1
        rows = parse_rankings(result, n)
        if h.question_id.endswith("_abs"):
            abstentions += 1
        else:
            gold = {
                k
                for k, key in enumerate(h.haystack_session_ids)
                if key in h.answer_session_ids
            }
            if not gold or not set(h.answer_session_ids) <= set(
                h.haystack_session_ids
            ):
                raise RuntimeError("Invalid reference set")
            scores.append([metric(r, gold) for r in rows])
        if len(elapsed) % 100 == 0:
            print("completed", len(elapsed), "failures", failures, flush=True)
    for i in pilot:
        digest.update(subset[i])
    print("pilot input+output commitment", digest.hexdigest())
    print(
        "histories",
        len(selected),
        "answerable",
        len(scores),
        "abstention",
        abstentions,
        "failures",
        failures,
    )
    print(
        "median worker ms, total worker s",
        round(statistics.median(elapsed) * 1000, 3),
        round(sum(elapsed), 3),
    )
    print("arm recall5 all5 mrr5 ndcg5")
    for j, key in enumerate(
        ["latest", "bm25", "hash_tfidf", "seed_only", "walk"]
    ):
        print(
            key,
            *(
                round(statistics.mean(row[j][k] for row in scores), 6)
                for k in range(4)
            ),
        )
    for j, name in [(1, "bm25"), (2, "hash_tfidf"), (3, "seed_only")]:
        d = [r[4][0] - r[j][0] for r in scores]
        print(
            "walk vs",
            name,
            "improve/tie/decline",
            sum(x > 0 for x in d),
            d.count(0),
            sum(x < 0 for x in d),
        )


if __name__ == "__main__":
    main()
