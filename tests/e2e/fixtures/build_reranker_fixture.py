"""Measure one pinned local reranker in a fresh process without recomputing vectors."""

import argparse
import asyncio
import platform
import resource
import sys
import time
from pathlib import Path
from typing import Literal

from galadril_scribe.retrieval_benchmarks import LocalReranker

# Keep direct CLI execution able to find the sibling benchmark module.
if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from retrieval_benchmark import RerankerCache, load_benchmark


class _Arguments(argparse.Namespace):
    model_cache: str
    backend: Literal["bge", "qwen"]


async def generate(
    cache: str, backend: Literal["bge", "qwen"], *, root: Path | None = None
) -> None:
    """Replace one backend's cache while keeping its source and query identities."""
    if root is None:
        root = Path(__file__).parent
    data = load_benchmark(root=root)
    model = LocalReranker(
        str(Path(cache) / f"{backend}-reranker"), backend=backend
    )
    scores: dict[str, dict[str, float]] = {}
    elapsed: list[float] = []
    texts = tuple(document.text for document in data.documents)
    for query in data.queries:
        started = time.perf_counter()
        values = await model.scores(query.text, texts)
        elapsed.append(time.perf_counter() - started)
        scores[query.id] = {
            document.id: score
            for document, score in zip(data.documents, values, strict=True)
        }

    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    measured = RerankerCache(
        profile=model.profile_id,
        scores=scores,
        seconds_per_query=tuple(elapsed),
        peak_rss_bytes=rss if sys.platform == "darwin" else rss * 1024,
        platform=platform.platform(),
    )
    rerankers = {**data.rerankers, backend: measured}
    if backend == "bge":
        data = data.model_copy(
            update={
                "reranking": measured.scores,
                "reranker_profile": measured.profile,
            }
        )
    updated = data.model_copy(update={"rerankers": rerankers})
    (root / "retrieval.json").write_text(
        updated.model_dump_json(exclude_unset=True) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model-cache", required=True)
    parser.add_argument("--backend", choices=("bge", "qwen"), required=True)
    arguments = _Arguments()
    parser.parse_args(namespace=arguments)
    asyncio.run(generate(arguments.model_cache, arguments.backend))
