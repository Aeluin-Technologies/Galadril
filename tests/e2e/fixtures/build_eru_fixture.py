"""Cache local Eru measurements independently of curated retrieval graph fixtures."""

import argparse
import asyncio
import hashlib
import time
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile

from galadril_scribe.retrieval import Fact
from galadril_scribe.retrieval_contracts import (
    FactCandidate,
    RecognizeFacts,
    UnitId,
)
from galadril_scribe.retrieval_eru import LocalEru, recognition_prompt
from pydantic import BaseModel, ConfigDict, Field, FiniteFloat
from retrieval_benchmark import (
    Benchmark,
    KnowledgeCache,
    RecognitionCache,
    Recognized,
    load_benchmark,
)

_PROGRESS_FILE = "eru-progress-v3.json"


class _Arguments(argparse.Namespace):
    model_cache: str


class _PassageMeasurement(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    facts: tuple[Fact, ...]
    seconds: FiniteFloat = Field(ge=0)


class _Progress(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    source_sha256: UnitId
    profile_id: UnitId
    documents: dict[UnitId, _PassageMeasurement] = Field(
        default_factory=dict, max_length=32
    )
    recognition: dict[UnitId, Recognized] = Field(
        default_factory=dict, max_length=16
    )


@dataclass(frozen=True, slots=True)
class _RecognitionJob:
    query_id: str
    prompt_sha256: str
    request: RecognizeFacts


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _recognition_jobs(data: Benchmark) -> tuple[_RecognitionJob, ...]:
    candidates = tuple(
        FactCandidate(
            passage_id=_digest(document.id),
            ordinal=ordinal,
            fact=fact,
            similarity=1.0,
        )
        for document in data.documents
        for ordinal, fact in enumerate(document.facts)
    )
    jobs: list[_RecognitionJob] = []
    for query in data.queries:
        request = RecognizeFacts(query=query.text, facts=candidates)
        jobs.append(
            _RecognitionJob(
                query.id, _digest(recognition_prompt(request)), request
            )
        )
    return tuple(jobs)


def _read_progress(
    path: Path,
    source_sha256: str,
    document_keys: dict[str, str],
    jobs: tuple[_RecognitionJob, ...],
) -> _Progress | None:
    if not path.exists():
        return None
    progress = _Progress.model_validate_json(path.read_bytes())
    if progress.source_sha256 != source_sha256:
        raise ValueError("Eru progress source changed")
    by_prompt = {job.prompt_sha256: job.request for job in jobs}
    if not progress.documents.keys() <= set(document_keys.values()) or (
        not progress.recognition.keys() <= by_prompt.keys()
    ):
        raise ValueError("Eru progress contains unknown evidence identities")
    for key, result in progress.recognition.items():
        candidates = tuple(candidate.fact for candidate in by_prompt[key].facts)
        if result.prompt_sha256 != key or any(
            fact not in candidates for fact in result.facts
        ):
            raise ValueError(
                "Eru progress contains invalid recognition evidence"
            )
    return progress


def _replace_text(path: Path, content: str) -> None:
    with NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=path.parent, delete=False
    ) as stream:
        temporary = Path(stream.name)
        try:
            stream.write(content)
            stream.close()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


async def _extract(knowledge: LocalEru, text: str) -> _PassageMeasurement:
    started = time.perf_counter()
    projection = await knowledge.extract(text)
    return _PassageMeasurement(
        facts=tuple(
            Fact(
                subject=fact.subject,
                predicate=fact.predicate,
                object=fact.object,
            )
            for fact in projection.facts
        ),
        seconds=time.perf_counter() - started,
    )


async def _record_extraction(
    data: Benchmark,
    document_keys: dict[str, str],
    path: Path,
    knowledge: LocalEru,
    progress: _Progress | None,
) -> _Progress:
    cached = progress.documents if progress is not None else {}
    first = next(
        (
            document
            for document in data.documents
            if document_keys[document.id] not in cached
        ),
        data.documents[0],
    )
    # The loaded artifact determines the profile. Reuse this extraction as the
    # first missing result, or only verify the profile for a complete checkpoint.
    sample = await _extract(knowledge, first.text)
    if progress is None:
        progress = _Progress(
            source_sha256=data.source_sha256, profile_id=knowledge.profile_id
        )
    elif knowledge.profile_id != progress.profile_id:
        raise ValueError("Eru progress model profile changed")
    first_key = document_keys[first.id]
    if first_key not in progress.documents:
        progress.documents[first_key] = sample
        _replace_text(path, progress.model_dump_json())

    for document in data.documents:
        key = document_keys[document.id]
        if key not in progress.documents:
            progress.documents[key] = await _extract(knowledge, document.text)
            _replace_text(path, progress.model_dump_json())
        print(
            "extracted",
            document.id,
            len(progress.documents[key].facts),
            flush=True,
        )
    return progress


async def _record_recognition(
    jobs: tuple[_RecognitionJob, ...],
    path: Path,
    knowledge: LocalEru,
    progress: _Progress,
) -> None:
    for job in jobs:
        key = job.prompt_sha256
        if key not in progress.recognition:
            result = await knowledge.recognize(job.request)
            if any(index >= len(job.request.facts) for index in result.indices):
                raise ValueError("Eru returned an unknown recognition index")
            progress.recognition[key] = Recognized(
                prompt_sha256=key,
                facts=tuple(
                    job.request.facts[index].fact for index in result.indices
                ),
            )
            _replace_text(path, progress.model_dump_json())
        print(
            "recognized",
            job.query_id,
            len(progress.recognition[key].facts),
            flush=True,
        )


async def generate(cache: str) -> None:
    """Refresh Eru outputs against the benchmark using a source- and profile-bound checkpoint."""
    data = load_benchmark()
    document_keys = {
        document.id: _digest(document.text) for document in data.documents
    }
    jobs = _recognition_jobs(data)
    path = Path(cache) / _PROGRESS_FILE
    progress = _read_progress(path, data.source_sha256, document_keys, jobs)
    knowledge = LocalEru(str(Path(cache) / "eru"))
    progress = await _record_extraction(
        data, document_keys, path, knowledge, progress
    )
    await _record_recognition(jobs, path, knowledge, progress)

    measured = {
        identity: progress.documents[key]
        for identity, key in document_keys.items()
    }
    updated = data.model_copy(
        update={
            "knowledge": KnowledgeCache(
                profile=progress.profile_id,
                documents={
                    identity: item.facts for identity, item in measured.items()
                },
                seconds_per_document=tuple(
                    item.seconds for item in measured.values()
                ),
            ),
            "recognition": RecognitionCache(
                model="local-eru:" + progress.profile_id,
                queries={
                    job.query_id: progress.recognition[job.prompt_sha256]
                    for job in jobs
                },
            ),
        }
    )
    output = Path(__file__).with_name("retrieval.json")
    _replace_text(output, updated.model_dump_json(exclude_unset=True) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model-cache", required=True)
    arguments = _Arguments()
    parser.parse_args(namespace=arguments)
    asyncio.run(generate(arguments.model_cache))
