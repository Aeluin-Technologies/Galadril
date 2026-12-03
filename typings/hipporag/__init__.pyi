"""Consumed HippoRAG 2.0.0a5 interfaces for the pinned upstream tree."""

from typing import Protocol, overload

import numpy as np
from numpy.typing import NDArray

from .utils.config_utils import BaseConfig
from .utils.misc_utils import (
    Chunk,
    NerRawOutput,
    QuerySolution,
    TripleRawOutput,
)

type _Triple = tuple[str, str, str]

class _EmbeddingModel(Protocol):
    def batch_encode(
        self, texts: list[str] | str, **kwargs: object
    ) -> NDArray[np.float32 | np.float64]: ...

class _ExtractionModel(Protocol):
    def infer(
        self, **kwargs: object
    ) -> tuple[str, dict[str, object], bool]: ...

class _OpenIE(Protocol):
    def batch_openie(
        self, rows: dict[str, dict[str, str]]
    ) -> tuple[dict[str, NerRawOutput], dict[str, TripleRawOutput]]: ...

class _Reranker(Protocol):
    def __call__(
        self,
        query: str,
        candidate_items: list[_Triple],
        candidate_indices: list[int],
        len_after_rerank: int,
    ) -> tuple[list[int], list[_Triple], dict[str, object]]: ...

class _Graph(Protocol):
    def delete_vertices(self, vertices: list[str], /) -> None: ...
    def add_vertices(self, vertices: list[str], /) -> None: ...
    def add_edges(
        self,
        edges: list[tuple[str, str]],
        /,
        *,
        attributes: dict[str, list[float]],
    ) -> None: ...

class HippoRAG:
    openie: _OpenIE
    rerank_filter: _Reranker | None
    graph: _Graph
    ready_to_retrieve: bool

    def __init__(
        self,
        *,
        global_config: BaseConfig | None = None,
        embedding_model: _EmbeddingModel | None = None,
        extraction_llm: _ExtractionModel | None = None,
        index_identity: str | None = None,
    ) -> None: ...
    def index(self, docs: list[str | Chunk]) -> None: ...
    def delete(self, docs_to_delete: list[str]) -> None: ...
    def prepare_retrieval_objects(self) -> None: ...
    def close(self) -> None: ...
    @overload
    def retrieve(
        self,
        queries: list[str],
        num_to_retrieve: int | None = None,
        gold_docs: None = None,
    ) -> list[QuerySolution]: ...
    @overload
    def retrieve(
        self,
        queries: list[str],
        num_to_retrieve: int | None,
        gold_docs: list[list[str]],
    ) -> tuple[list[QuerySolution], dict[str, float]]: ...
    @overload
    def retrieve(
        self,
        queries: list[str],
        num_to_retrieve: int | None = None,
        *,
        gold_docs: list[list[str]],
    ) -> tuple[list[QuerySolution], dict[str, float]]: ...
