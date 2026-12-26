"""Frozen Galadril text embeddings and Scribe ranking for one admitted study."""

from __future__ import annotations

import hashlib
import math
from importlib.metadata import version
from pathlib import Path
from typing import Final

from galadril_scribe.retrieval import fuse_ranks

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


class Encoder:
    """Single-owner, offline text encoder. Call close on every terminal path."""

    def __init__(self, directory: Path, *, metal: bool = False) -> None:
        path = directory.resolve(strict=True) / WEIGHT
        _verify(path)
        from galadril_inference.models.embedding.qwen3 import (
            Qwen3EmbeddingModel,
        )
        from llama_cpp import Llama, llama_supports_gpu_offload

        if metal and not llama_supports_gpu_offload():
            raise ValueError("Accelerator unavailable")
        self._closed = False
        self._vocabulary = Llama(
            model_path=str(path), vocab_only=True, verbose=False
        )
        self._model = Qwen3EmbeddingModel()
        self.profile = hashlib.sha256(
            f"{REVISION}:{DIGEST}:{RUNTIME}:q8_0:{metal}:last:l2:{CONTEXT}:{DIMENSIONS}:{TASK}".encode()
        ).hexdigest()
        try:
            self._model.load(
                str(path.parent),
                compute_type="q8_0",
                n_gpu_layers=-1 if metal else 0,
                n_ctx=CONTEXT,
                local_snapshot=True,
            )
            _verify(path)
        except BaseException:
            self.close()
            raise

    def close(self) -> None:
        """Release both native handles."""
        if not self._closed:
            self._closed = True
            try:
                self._model.cleanup()
            finally:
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
            raise ValueError("Query template exceeds character limit")
        count = len(self._vocabulary.tokenize(value.encode()))
        if not 1 <= count <= (2048 if query else CONTEXT):
            raise ValueError("Text exceeds token limit")
        return count

    def prefix(self, text: str, limit: int = 512) -> str:
        """Extract a complete Unicode prefix for context packing, excluding BOS."""
        if self._closed or not 1 <= limit <= 512 or len(text) > 16384:
            raise ValueError("Invalid packing request")
        tokens = self._vocabulary.tokenize(text.encode(), add_bos=False)
        if len(tokens) <= limit:
            return text
        for size in range(limit, 0, -1):
            try:
                part = self._vocabulary.detokenize(tokens[:size]).decode()
            except UnicodeDecodeError:
                continue
            if not text.startswith(part):
                raise ValueError("Tokenizer changed source text")
            if (
                len(self._vocabulary.tokenize(part.encode(), add_bos=False))
                <= limit
            ):
                return part
        return ""

    def encode(self, texts: tuple[str, ...], *, query: bool = False) -> Matrix:
        """Embed in source order without truncation, cross-history cache or fallback."""
        if not 1 <= len(texts) <= (1 if query else 256):
            raise ValueError("Invalid batch size")
        counts = tuple(self.count(t, query=query) for t in texts)
        output: list[Vector] = []
        for text, count in zip(texts, counts, strict=True):
            rows, tokens = self._model.pooled_batch(
                (text,),
                dimensions=DIMENSIONS,
                instruction=TASK if query else "",
            )
            if tokens != count or len(rows) != 1:
                raise ValueError("Embedding contract changed")
            output.append(_validated(rows[0]))
        return tuple(output)
