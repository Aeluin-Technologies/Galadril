"""Frozen Galadril text embeddings and Scribe ranking for one admitted study."""

from __future__ import annotations

import hashlib
import math
from collections.abc import Callable
from importlib.metadata import version
from pathlib import Path
from typing import Final

from pydantic import BaseModel, ConfigDict, NonNegativeInt, model_validator

Vector = tuple[float, ...]
Matrix = tuple[Vector, ...]
WEIGHT: Final = "Qwen3-Embedding-0.6B-Q8_0.gguf"
DIGEST: Final = (
    "06507c7b42688469c4e7298b0a1e16deff06caf291cf0a5b278c308249c3e439"
)
REVISION: Final = "370f27d7550e0def9b39c1f16d3fbaa13aa67728"
TASK: Final = "Given a question, retrieve passages that contain evidence answering the question."
DIMENSIONS: Final = 1024
CONTEXT: Final = 8192
RUNTIME: Final = "0.3.36"


def _validated(vector: Vector) -> Vector:
    if (
        len(vector) != DIMENSIONS
        or not all(math.isfinite(value) for value in vector)
        or not math.isclose(
            math.fsum(value * value for value in vector), 1.0, abs_tol=1e-5
        )
    ):
        raise ValueError("Invalid trained embedding")
    return vector


def dense_scores(query: Vector, documents: Matrix) -> tuple[float, ...]:
    """Return one cosine per occurrence, preserving the Hotpot rounding policy."""
    _validated(query)
    return tuple(
        max(
            -1.0,
            min(
                1.0,
                math.fsum(
                    a * b for a, b in zip(query, _validated(row), strict=True)
                ),
            ),
        )
        for row in documents
    )


def dense_order(query: Vector, documents: Matrix) -> tuple[int, ...]:
    """Stable descending cosine over opaque chronological ordinals."""
    scores = dense_scores(query, documents)
    return tuple(sorted(range(len(scores)), key=lambda i: (-scores[i], i)))


def hybrid_order(
    lexical: tuple[int, ...], semantic: tuple[int, ...]
) -> tuple[int, ...]:
    """Fuse the supplied candidate lists using the deployed Scribe RRF rule."""
    from galadril_scribe.retrieval import fuse_ranks

    for row in (lexical, semantic):
        if (
            len(row) > 256
            or any(type(i) is not int or not 0 <= i < 2**32 for i in row)
            or len(set(row)) != len(row)
        ):
            raise ValueError("Invalid occurrence ranks")
    branches = [[f"{i:010d}" for i in row] for row in (lexical, semantic)]
    return tuple(int(key) for key, _ in fuse_ranks(branches, constant=60))


def _verify(path: Path) -> None:
    if (
        path.is_symlink()
        or not path.is_file()
        or path.stat().st_size != 639150592
    ):
        raise ValueError("Missing or incorrect Qwen snapshot")
    with path.open("rb") as source:
        if hashlib.file_digest(source, "sha256").hexdigest() != DIGEST:
            raise ValueError("Qwen digest mismatch")
    if version("llama-cpp-python") != RUNTIME:
        raise ValueError("Incorrect benchmark runtime")


THREADS: Final = 2


def profile(metal: bool) -> str:
    """Identify both the preprocessing contract and the execution mode."""
    return hashlib.sha256(
        f"{REVISION}:{DIGEST}:{RUNTIME}:q8_0:{metal}:{THREADS}:last:l2:{CONTEXT}:{DIMENSIONS}:{TASK}".encode()
    ).hexdigest()


class Quota(ValueError):
    """A known token or input limit prevents completing the current history."""


class Usage(BaseModel):
    """Cumulative submitted tokens and observed device high water in bytes."""

    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")
    document: NonNegativeInt = 0
    auxiliary: NonNegativeInt = 0
    probes: NonNegativeInt = 0
    prefix: NonNegativeInt = 0
    query: NonNegativeInt = 0
    device_peak: NonNegativeInt = 0

    @model_validator(mode="after")
    def check_limits(self) -> Usage:
        """Reject a combined auxiliary overflow even across separate calls."""
        if (
            self.document > 2**21
            or self.auxiliary + self.probes + self.prefix + self.query > 2**21
            or self.device_peak > 6 * 2**30
        ):
            raise ValueError("Exceeded feature budget")
        return self

    def debit(
        self,
        *,
        document: int = 0,
        auxiliary: int = 0,
        probes: int = 0,
        prefix: int = 0,
        query: int = 0,
        device_peak: int = 0,
    ) -> Usage:
        """Reserve a nonnegative increment before inference."""
        if min(document, auxiliary, probes, prefix, query, device_peak) < 0:
            raise ValueError("Invalid feature debit")
        if (
            self.document + document > 2**21
            or self.auxiliary
            + self.probes
            + self.prefix
            + self.query
            + auxiliary
            + probes
            + prefix
            + query
            > 2**21
        ):
            raise Quota("Feature token budget exhausted")
        return Usage(
            document=self.document + document,
            auxiliary=self.auxiliary + auxiliary,
            probes=self.probes + probes,
            prefix=self.prefix + prefix,
            query=self.query + query,
            device_peak=max(device_peak, self.device_peak),
        )


class Tokenizer:
    """Independent admission and packing without loading trained model layers."""

    def __init__(
        self,
        directory: Path,
        *,
        metal: bool = False,
        device: Callable[[], int] | None = None,
    ) -> None:
        path = directory.resolve(strict=True) / WEIGHT
        _verify(path)
        self._path = path
        from llama_cpp import Llama, llama_supports_gpu_offload

        if metal and not llama_supports_gpu_offload():
            raise ValueError("Accelerator unavailable")
        if (device is not None) != metal:
            raise ValueError("Missing or unexpected accelerator meter")
        self._device = device
        self.meter = Usage(device_peak=device() if device else 0)
        self._closed = False
        self._vocabulary = Llama(
            model_path=str(path),
            vocab_only=True,
            verbose=False,
            n_threads=THREADS,
            n_threads_batch=THREADS,
        )
        self.profile = profile(metal)
        try:
            _verify(path)
        except BaseException:
            self._vocabulary.close()
            raise

    def close(self) -> None:
        """Release the native vocabulary without touching a model."""
        if not self._closed:
            self._closed = True
            self._vocabulary.close()

    def count(self, text: str, *, query: bool = False) -> int:
        """Count actual tokenizer input, including the query instruction."""
        if (
            self._closed
            or len(text) > (2048 if query else 16384)
            or not text.strip()
        ):
            raise ValueError("Invalid embedding request")
        value = f"Instruct: {TASK}\nQuery: {text}" if query else text
        if query and len(value) > 2048:
            raise Quota("Query template exceeds character limit")
        count = len(self._vocabulary.tokenize(value.encode()))
        self.meter = self.meter.debit(probes=count)
        if not 1 <= count <= (2048 if query else CONTEXT):
            raise Quota("Text exceeds token limit")
        return count

    def prefix(self, text: str, limit: int = 512) -> str:
        """Extract a complete Unicode prefix for context packing, excluding BOS."""
        if self._closed or not 1 <= limit <= 512 or len(text) > 16384:
            raise ValueError("Invalid packing request")
        tokens = self._vocabulary.tokenize(text.encode(), add_bos=False)
        self.meter = self.meter.debit(prefix=len(tokens))
        if len(tokens) <= limit:
            return text
        for size in range(limit, 0, -1):
            try:
                part = self._vocabulary.detokenize(tokens[:size]).decode()
            except UnicodeDecodeError:
                continue
            if not text.startswith(part):
                raise ValueError("Tokenizer changed source text")
            retained = len(
                self._vocabulary.tokenize(part.encode(), add_bos=False)
            )
            self.meter = self.meter.debit(prefix=retained)
            if retained <= limit:
                return part
        return ""


class Encoder(Tokenizer):
    """Single-owner, offline text encoder. Call close on every terminal path."""

    def __init__(
        self,
        directory: Path,
        *,
        metal: bool = False,
        device: Callable[[], int] | None = None,
    ) -> None:
        super().__init__(directory, metal=metal, device=device)
        path = self._path
        try:
            from galadril_inference.models.embedding.qwen3 import (
                Qwen3EmbeddingModel,
            )

            self._model = Qwen3EmbeddingModel()
        except BaseException:
            super().close()
            raise
        try:
            self._model.load(
                str(path.parent),
                compute_type="q8_0",
                n_gpu_layers=-1 if metal else 0,
                n_ctx=CONTEXT,
                local_snapshot=True,
                threads=THREADS,
            )
            if device is not None:
                allocated = device()
                if allocated <= self.meter.device_peak:
                    raise ValueError("Accelerator allocation unavailable")
                self.meter = self.meter.debit(device_peak=allocated)
            _verify(path)
        except BaseException:
            self.close()
            raise

    def close(self) -> None:
        """Release both native handles."""
        if not self._closed:
            try:
                self._model.cleanup()
            finally:
                super().close()

    def encode(
        self,
        texts: tuple[str, ...],
        *,
        query: bool = False,
        auxiliary: bool = False,
    ) -> Matrix:
        """Embed in source order without truncation, cross-history cache or fallback."""
        if (query and auxiliary) or not 1 <= len(texts) <= (
            1 if query else 6144 if auxiliary else 256
        ):
            raise ValueError("Invalid batch size")
        counts = tuple(self.count(t, query=query) for t in texts)
        output: list[Vector] = []
        for text, count in zip(texts, counts, strict=True):
            self.meter = self.meter.debit(
                document=0 if query or auxiliary else count,
                auxiliary=count if auxiliary else 0,
                query=count if query else 0,
                # pooled_batch also validates token length before native embed.
                probes=count,
            )
            rows, tokens = self._model.pooled_batch(
                (text,),
                dimensions=DIMENSIONS,
                instruction=TASK if query else "",
            )
            if self._device is not None:
                self.meter = self.meter.debit(device_peak=self._device())
            if tokens != count or len(rows) != 1:
                raise ValueError("Embedding contract changed")
            output.append(_validated(rows[0]))
        return tuple(output)
