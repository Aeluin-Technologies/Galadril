"""Private, one-query index over the pinned HippoRAG 2 implementation.

Only sanitized, ordered text and independently extracted local facts enter this
module. The caller owns model provenance, query timing, budgets and sandboxing.
A history requires a new index and an empty disposable parent for private files.
"""

import logging
from collections.abc import Iterator
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from dataclasses import dataclass
from hashlib import sha256
from importlib import import_module
from math import isfinite
from os import devnull
from pathlib import Path
from tempfile import TemporaryDirectory
from types import TracebackType
from typing import Self

from galadril_scribe.official_hipporag import (
    UPSTREAM_COMMIT,
    OfficialHippoRAG,
    triple,
)
from galadril_scribe.retrieval import Fact, Passage

_COMMIT = "d5c8329422e0a0b834a15874545cb6a74b4f9b26"
_RETRIEVER = "3935854368bb11e960323c31fb3cc67bee9e393079ce522711586d5e643bdb46"
type Triples = tuple[tuple[str, str, str], ...]
type Vector = tuple[float, ...]


class Refused(ValueError):
    """The grader counts this history as a failure with zero credit."""


class HiddenError(Refused):
    """The retriever swallowed an error before returning a ranking."""


class MissingSeeds(Refused):
    """No seeds survived despite the nonempty approved inventory."""


class _Failures(logging.Filter):
    failed = False

    def filter(self, record: logging.LogRecord) -> bool:
        if record.levelno >= logging.ERROR:
            self.failed = True
        return False


@dataclass(frozen=True, slots=True)
class Scope:
    """Ordered embedded input values with the exact upstream storage keys."""

    passages: tuple[Passage, ...]
    keys: tuple[str, ...]
    inputs: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Ranking:
    """Passage ordinals before budgeted session collapse and observed execution path."""

    order: tuple[int, ...]
    used_graph: bool
    upstream_order: tuple[int, ...]
    aliases: int


def prepare(texts: tuple[str, ...], facts: tuple[Triples, ...]) -> Scope:
    """Bind the complete history before query exposure, preserving duplicate texts."""
    if not 1 <= len(texts) <= 256 or len(facts) != len(texts):
        raise Refused
    passages: list[Passage] = []
    aliases: dict[str, Triples] = {}
    try:
        for i, (text, rows) in enumerate(zip(texts, facts, strict=True)):
            if len(rows) > 8 or aliases.setdefault(text, rows) != rows:
                raise Refused
            grounded = tuple(
                Fact(subject=s, predicate=p, object=o) for s, p, o in rows
            )
            if any(not all(triple(fact)) for fact in grounded):
                raise Refused
            passages.append(Passage(id=f"p{i:03d}", text=text, facts=grounded))
        items = tuple(passages)
        inputs = OfficialHippoRAG.embedding_inputs(items)
    except ValueError:
        raise Refused from None
    return Scope(items, tuple(inputs), tuple(inputs.values()))


def _check_pin() -> None:
    module = import_module(OfficialHippoRAG.implementation_module)
    if (
        UPSTREAM_COMMIT != _COMMIT
        or module.__name__ != "hipporag.HippoRAG"
        or not module.__file__
        or sha256(Path(module.__file__).read_bytes()).hexdigest() != _RETRIEVER
    ):
        raise Refused


@contextmanager
def _private() -> Iterator[None]:
    # The worker is single-threaded. Upstream progress and failures can include text.
    with (
        open(devnull, "w", encoding="utf-8") as sink,
        redirect_stdout(sink),
        redirect_stderr(sink),
    ):
        try:
            yield
        except Refused:
            raise
        except Exception:
            raise Refused from None


class Index:
    """One fresh upstream index with a single consuming query attempt."""

    def __init__(
        self,
        parent: Path,
        scope: Scope,
        vectors: tuple[Vector, ...],
        profile: str,
    ) -> None:
        self._parent = parent
        self._scope = scope
        self._vectors = vectors
        self._profile = profile
        self._directory: TemporaryDirectory[str] | None = None
        self._engine: OfficialHippoRAG | None = None
        self._spent = False

    def __enter__(self) -> Self:
        """Index all authorized passages, with no mutable cross-history cache."""
        if self._directory is not None or len(self._scope.keys) != len(
            self._vectors
        ):
            raise Refused
        with _private():
            _check_pin()
            self._directory = TemporaryDirectory(dir=self._parent)
            try:
                self._engine = OfficialHippoRAG(
                    Path(self._directory.name),
                    self._scope.passages,
                    dict(zip(self._scope.keys, self._vectors, strict=True)),
                    profile=self._profile,
                )
            except BaseException:
                self._directory.cleanup()
                raise
        return self

    def __exit__(
        self,
        error_type: type[BaseException] | None,
        error: BaseException | None,
        trace: TracebackType | None,
    ) -> None:
        """Close upstream handles and discard the index on every terminal path."""
        with _private():
            try:
                if self._engine is not None:
                    self._engine.close()
                    self._engine = None
            finally:
                if self._directory is not None:
                    self._directory.cleanup()

    def retrieve(self, query: str, vector: Vector) -> Ranking:
        """Admit all local facts for upstream linking, detecting silent rerank errors."""
        if self._spent or self._engine is None:
            raise Refused
        self._spent = True
        recognized = tuple(
            fact for p in self._scope.passages for fact in p.facts
        )
        with _private():
            if not query.strip():
                raise Refused
            logger = logging.getLogger(OfficialHippoRAG.implementation_module)
            if not logger.isEnabledFor(logging.ERROR):
                raise Refused
            monitor = _Failures()
            logger.addFilter(monitor)
            try:
                rows = self._engine.retrieve(
                    query, vector, recognized=recognized
                )
            finally:
                logger.removeFilter(monitor)
            if monitor.failed:
                raise HiddenError
            if recognized and not self._engine.used_graph:
                raise MissingSeeds
            # With all facts approved, only an empty inventory can use ordinary DPR.
            if self._engine.used_graph != bool(recognized):
                raise Refused
            positions = {p.id: i for i, p in enumerate(self._scope.passages)}
            order = tuple(positions[key] for key, _ in rows)
            if sorted(order) != list(range(len(positions))) or not all(
                isfinite(score) for _, score in rows
            ):
                raise Refused
            canonical = sorted(
                rows, key=lambda row: (-row[1], positions[row[0]])
            )
            aliases = len(positions) - len(
                {p.text for p in self._scope.passages}
            )
            return Ranking(
                tuple(positions[key] for key, _ in canonical),
                self._engine.used_graph,
                order,
                aliases,
            )
