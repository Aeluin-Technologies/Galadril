"""Cache local model outputs for a label-independent, fixed HotpotQA smoke sample."""

import argparse
import asyncio
import hashlib
from pathlib import Path
from typing import Literal

from galadril_scribe.retrieval_benchmarks import (
    LegacyTextEmbeddings as LocalEmbeddings,
)
from galadril_scribe.retrieval_benchmarks import LocalReranker
from galadril_scribe.retrieval_contracts import EmbedTexts
from hotpot_benchmark import (
    HotpotCache,
    HotpotQuestion,
    subset_digest,
    validate_vectors,
    vector_key,
)
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

_COMMIT = "d5c8329422e0a0b834a15874545cb6a74b4f9b26"
_SOURCE = f"https://github.com/OSU-NLP-Group/HippoRAG/blob/{_COMMIT}/reproduce/dataset/hotpotqa.json"
_SELECTION = (
    "Twenty hard bridge and twenty hard comparison questions with ten contexts; "
    "ascending SHA256(question_id); no quality-based exclusions."
)


class _Arguments(argparse.Namespace):
    source: Path
    output: Path
    cache: str
    stage: Literal["embed", "rerank"]


class SourceQuestion(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str = Field(alias="_id")
    question: str
    kind: Literal["bridge", "comparison"] = Field(alias="type")
    level: str
    context: tuple[tuple[str, tuple[str, ...]], ...]
    supporting_facts: tuple[tuple[str, int], ...]


def _select_questions(content: bytes) -> tuple[HotpotQuestion, ...]:
    rows = TypeAdapter(list[SourceQuestion]).validate_json(content)
    questions: list[HotpotQuestion] = []
    for kind in ("bridge", "comparison"):
        selected = sorted(
            (
                row
                for row in rows
                if row.kind == kind
                and row.level == "hard"
                and len(row.context) == 10
            ),
            key=lambda row: hashlib.sha256(row.id.encode()).hexdigest(),
        )[:20]
        questions.extend(
            HotpotQuestion(
                id=row.id,
                question=row.question,
                kind=row.kind,
                context=dict(row.context),
                supporting_facts=row.supporting_facts,
            )
            for row in selected
        )
    if len(questions) != 40:
        raise ValueError("Incomplete HotpotQA strata")
    if len({question.id for question in questions}) != len(questions):
        raise ValueError("Duplicate HotpotQA question identities")
    for question in questions:
        question.validate_supporting_sentences()
    return tuple(questions)


def _texts(
    questions: tuple[HotpotQuestion, ...], *, query: bool
) -> tuple[str, ...]:
    if query:
        return tuple(dict.fromkeys(question.question for question in questions))
    return tuple(
        dict.fromkeys(
            text for question in questions for text in question.texts().values()
        )
    )


def _validate_checkpoint(
    data: HotpotCache, questions: tuple[HotpotQuestion, ...]
) -> None:
    if (
        data.subset_sha256 != subset_digest(questions)
        or data.questions != questions
        or data.selection != _SELECTION
    ):
        raise ValueError("Cached HotpotQA subset changed")

    keys = {
        vector_key(text, query=query)
        for query in (False, True)
        for text in _texts(questions, query=query)
    }
    if not data.vectors.keys() <= keys or (
        data.vectors and not data.embedding_profile
    ):
        raise ValueError("Invalid HotpotQA embedding checkpoint")
    validate_vectors(data.vectors)

    titles = {question.id: question.context.keys() for question in questions}
    if not data.reranking.keys() <= titles.keys() or (
        data.reranking and not data.reranker_profile
    ):
        raise ValueError("Invalid HotpotQA reranking checkpoint")
    for question_id, scores in data.reranking.items():
        if scores.keys() != titles[question_id]:
            raise ValueError("Incomplete HotpotQA reranking cache")


async def _embed(data: HotpotCache, cache: str) -> HotpotCache:
    model = LocalEmbeddings(cache)
    vectors = data.vectors.copy()
    profile = data.embedding_profile
    for query in (False, True):
        candidates = (
            (vector_key(text, query=query), text)
            for text in _texts(data.questions, query=query)
        )
        pairs = tuple(
            (key, text) for key, text in candidates if key not in vectors
        )
        for offset in range(0, len(pairs), 16):
            batch = pairs[offset : offset + 16]
            embedded = await model.embed(
                EmbedTexts(texts=tuple(text for _, text in batch), query=query)
            )
            if profile and embedded.profile_id != profile:
                raise ValueError("HotpotQA embedding profile changed")
            profile = embedded.profile_id
            added = {
                key: vector
                for (key, _), vector in zip(
                    batch, embedded.vectors, strict=True
                )
            }
            validate_vectors(added)
            vectors.update(added)
    print(f"Cached {len(vectors)} native HotpotQA embeddings", flush=True)
    return data.model_copy(
        update={"embedding_profile": profile, "vectors": vectors}
    )


async def _rerank(data: HotpotCache, cache: str) -> HotpotCache:
    reranker = LocalReranker(cache, backend="bge")
    scores = data.reranking.copy()
    profile = data.reranker_profile
    for question in data.questions:
        if question.id in scores:
            continue
        texts = question.texts()
        values = await reranker.scores(question.question, tuple(texts.values()))
        if profile and profile != reranker.profile_id:
            raise ValueError("HotpotQA reranker profile changed")
        profile = reranker.profile_id
        scores[question.id] = dict(zip(texts, values, strict=True))
    print(f"Cached {len(data.questions)} HotpotQA rerankings", flush=True)
    return data.model_copy(
        update={"reranker_profile": profile, "reranking": scores}
    )


async def generate(
    source: Path, output: Path, cache: str, stage: Literal["embed", "rerank"]
) -> None:
    """Resume one model stage only against the supplied source and selected contexts."""
    content = source.read_bytes()
    source_digest = hashlib.sha256(content).hexdigest()
    previous = (
        HotpotCache.model_validate_json(output.read_bytes())
        if stage == "rerank" or output.exists()
        else None
    )
    if previous is not None and (
        previous.source_sha256 != source_digest
        or previous.source_url != _SOURCE
    ):
        raise ValueError("Cached HotpotQA source changed")
    questions = _select_questions(content)
    if previous is None:
        data = HotpotCache(
            source_url=_SOURCE,
            source_sha256=source_digest,
            subset_sha256=subset_digest(questions),
            license="CC-BY-SA-4.0",
            selection=_SELECTION,
            questions=questions,
            embedding_profile="",
            vectors={},
        )
    else:
        _validate_checkpoint(previous, questions)
        data = previous

    result = await (
        _embed(data, cache) if stage == "embed" else _rerank(data, cache)
    )
    output.write_text(result.model_dump_json() + "\n", encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--cache", required=True)
    parser.add_argument("--stage", choices=("embed", "rerank"), required=True)
    arguments = _Arguments()
    parser.parse_args(namespace=arguments)
    asyncio.run(
        generate(
            arguments.source, arguments.output, arguments.cache, arguments.stage
        )
    )
