"""BGE-M3 ONNX embedding with bounded text and validated tensor contracts."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Final, Protocol, TypedDict, TypeIs

import numpy as np
from numpy.typing import NDArray
from structlog.stdlib import get_logger

from galadril_inference.common.exceptions import (
    ModelLoadError,
    SchemaValidationError,
)
from galadril_inference.common.types import (
    ModelMeta,
    ModelSchema,
    PredictionRequest,
    PredictionResult,
)
from galadril_inference.models.base import BaseModel
from galadril_inference.models.runtime import (
    OnnxSession,
    create_session,
    run_tensors,
)

if TYPE_CHECKING:
    from tokenizers import Encoding

logger = get_logger(__name__)

_MODEL_NAME: Final = "bge_m3"
_MODEL_VERSION: Final = "1.1.0"
_TOKENIZER_REPO: Final = "BAAI/bge-m3"
_TOKENIZER_REVISION: Final = "b28ce2a6fcc9c75ef1c0619575d0ec19af760082"
_ONNX_REPO: Final = "Xenova/bge-m3"
_ONNX_REVISION: Final = "4de13258303883538bd53b696b452bf8099f0858"
_MAX_TOKENS: Final = 8192
_MAX_TEXT_LENGTH: Final = 65536
_MAX_VECTOR_DIMENSION: Final = 1024
_MAX_TOKENIZER_BYTES: Final = 32 * 1024**2
_MAX_ONNX_FILE_BYTES: Final = 3 * 1024**3
_SIMILARITY_BLOCK_ROWS: Final = 128
_INPUT_NAMES: Final = frozenset(
    {"input_ids", "attention_mask", "token_type_ids"}
)

type _Tensor = np.ndarray[tuple[int, ...], np.dtype[np.generic]]
type _Real = np.float16 | np.float32 | np.float64
type _FloatTensor = np.ndarray[tuple[int, ...], np.dtype[_Real]]
type _FloatVector = np.ndarray[tuple[int], np.dtype[_Real]]
type _FloatRows = np.ndarray[tuple[int, int], np.dtype[_Real]]


class _Tokenizer(Protocol):
    def enable_truncation(self, max_length: int, /) -> None: ...

    def token_to_id(self, token: str, /) -> int | None: ...

    def encode(self, text: str, /) -> Encoding: ...


class _RowNorm(Protocol):
    def __call__(
        self, rows: _FloatRows, /, *, axis: int, keepdims: bool
    ) -> _FloatTensor: ...


class _FloatVectorEncoder(Protocol):
    def tolist(self) -> list[list[float]]: ...


def _configure_tokenizer(tokenizer: _Tokenizer) -> frozenset[int]:
    tokenizer.enable_truncation(_MAX_TOKENS)
    return frozenset(
        index
        for token in ("<s>", "</s>", "<pad>", "<unk>")
        if (index := tokenizer.token_to_id(token)) is not None
    )


@dataclass(frozen=True, slots=True)
class _LoadedEncoder:
    """Hold a compatible session, tokenizer, and vocabulary as one snapshot."""

    session: OnnxSession
    tokenizer: _Tokenizer
    input_names: frozenset[str]
    special_tokens: frozenset[int]


class _Embedding(TypedDict):
    dense: list[float]
    sparse: dict[str, float]
    colbert: list[list[float]]


class _TensorContractError(ValueError):
    """Report a safe graph contract violation without raw dependency details."""


def _model_files(compute_type: str) -> tuple[str, ...]:
    match compute_type:
        case "float16" | "fp16":
            return ("onnx/model_fp16.onnx",)
        case "int8":
            return ("onnx/model_int8.onnx",)
        case "int4" | "q4":
            return ("onnx/model_q4.onnx",)
        case "default" | "auto" | "float32" | "fp32":
            return ("onnx/model.onnx", "onnx/model.onnx_data")
        case _:
            raise ValueError("Unsupported BGE-M3 ONNX compute type.")


def _require_artifact_file(path: Path, label: str, max_bytes: int) -> None:
    if not path.is_file() or not 0 < path.stat().st_size <= max_bytes:
        raise ValueError(
            f"{label} must be a non-empty file within its size limit."
        )


def _input_names(session: OnnxSession) -> frozenset[str]:
    """Accept only the one-text tokenizer's integer input tensors."""
    names: set[str] = set()
    for entry in session.get_inputs():
        if entry.name not in _INPUT_NAMES or entry.name in names:
            raise _TensorContractError("Unsupported ONNX input names.")
        shape = entry.shape
        if shape is not None:
            if len(shape) != 2 or (isinstance(shape[0], int) and shape[0] != 1):
                raise _TensorContractError(
                    "ONNX inputs must accept a batch of one text."
                )
            if isinstance(shape[1], int) and not 1 <= shape[1] <= _MAX_TOKENS:
                raise _TensorContractError(
                    "ONNX input sequence length exceeds the token limit."
                )
        names.add(entry.name)
    if "input_ids" not in names:
        raise _TensorContractError("ONNX model must accept token IDs.")
    return frozenset(names)


def _encode(
    loaded: _LoadedEncoder, text: str
) -> tuple[Encoding, Mapping[str, NDArray[np.int64]]]:
    encoded = loaded.tokenizer.encode(text)
    token_ids = encoded.ids
    length = len(token_ids)
    if not 1 <= length <= _MAX_TOKENS:
        raise _TensorContractError(
            "Tokenizer produced an invalid number of tokens."
        )
    feeds = {"input_ids": np.asarray([token_ids], dtype=np.int64)}
    for name in loaded.input_names - {"input_ids"}:
        values = (
            encoded.attention_mask
            if name == "attention_mask"
            else encoded.type_ids
        )
        if len(values) != length:
            raise _TensorContractError("Tokenizer input lengths do not match.")
        feeds[name] = np.asarray([values], dtype=np.int64)
    return encoded, feeds


def _is_float(value: _Tensor) -> TypeIs[_FloatTensor]:
    return value.dtype in (
        np.dtype(np.float16),
        np.dtype(np.float32),
        np.dtype(np.float64),
    )


def _float_tensor(value: _Tensor, name: str) -> _FloatTensor:
    if not _is_float(value) or not np.isfinite(value).all():
        raise _TensorContractError(
            f"ONNX {name} must be a finite floating tensor."
        )
    return value


def _rows(value: _FloatTensor) -> TypeIs[_FloatRows]:
    return value.ndim == 2


def _vectors(value: _FloatTensor) -> list[list[float]]:
    if not _rows(value):
        raise _TensorContractError(
            "ONNX embedding rows must be two dimensional."
        )
    return _serialize_vectors(value)


def _serialize_vectors(value: _FloatVectorEncoder) -> list[list[float]]:
    return value.tolist()


def _normalize_rows(rows: _FloatRows, l2_norm: _RowNorm) -> _FloatRows:
    if rows.dtype == np.float16:
        rows = rows.astype(np.float32)
    norms = l2_norm(rows, axis=1, keepdims=True)
    np.add(norms, 1e-9, out=norms)
    normalized = np.empty_like(rows)
    np.divide(rows, norms, out=normalized)
    return normalized


def _lexical_weights(
    weights: _FloatVector, encoded: Encoding, special_tokens: frozenset[int]
) -> dict[str, float]:
    """Keep the greatest positive score for each ordinary, unpadded token."""
    best: dict[int, float] = {}
    for value, token_id, attended, special in zip(
        weights,
        encoded.ids,
        encoded.attention_mask,
        encoded.special_tokens_mask,
        strict=True,
    ):
        score = float(value)
        if attended and not special and token_id not in special_tokens:
            if score > best.get(token_id, 0.0):
                best[token_id] = score
    return {str(token_id): score for token_id, score in best.items()}


def _embedding(
    outputs: Sequence[_Tensor],
    encoded: Encoding,
    special_tokens: frozenset[int],
) -> _Embedding:
    token_count = len(encoded.ids)
    if not outputs:
        raise _TensorContractError("ONNX model returned no embedding tensors.")

    if len(outputs) < 3:
        # Xenova's base export has only XLM-R hidden states. It has no lexical head.
        hidden = outputs[0]
        hidden_shape = hidden.shape
        if (
            len(hidden_shape) != 3
            or hidden_shape[:2] != (1, token_count)
            or not 1 <= hidden_shape[2] <= _MAX_VECTOR_DIMENSION
        ):
            raise _TensorContractError(
                "ONNX hidden state shape does not match the tokens."
            )
        rows = _float_tensor(hidden, "hidden state").reshape(
            token_count, hidden_shape[2]
        )
        vectors = _vectors(_normalize_rows(rows, np.linalg.norm))
        return {"dense": vectors[0].copy(), "sparse": {}, "colbert": vectors}

    dense, sparse, colbert = outputs[:3]
    dense_shape = dense.shape
    if (
        len(dense_shape) != 2
        or dense_shape[0] != 1
        or not 1 <= dense_shape[1] <= _MAX_VECTOR_DIMENSION
    ):
        raise _TensorContractError(
            "ONNX dense head shape does not match one text."
        )
    if sparse.shape not in ((1, token_count), (1, token_count, 1)):
        raise _TensorContractError(
            "ONNX sparse head shape does not match the tokens."
        )
    colbert_shape = colbert.shape
    if (
        len(colbert_shape) != 3
        or colbert_shape[0] != 1
        or not 1 <= colbert_shape[1] <= token_count
        or not 1 <= colbert_shape[2] <= _MAX_VECTOR_DIMENSION
    ):
        raise _TensorContractError(
            "ONNX colbert head shape does not match the tokens."
        )

    dense_rows = _vectors(_float_tensor(dense, "dense head"))
    token_weights = _float_tensor(sparse, "sparse head").reshape((token_count,))
    colbert_rows = _vectors(
        _float_tensor(colbert, "colbert head").reshape(
            colbert_shape[1], colbert_shape[2]
        )
    )
    return {
        "dense": dense_rows[0],
        "sparse": _lexical_weights(token_weights, encoded, special_tokens),
        "colbert": colbert_rows,
    }


class BgeM3Model(BaseModel):
    """BGE-M3 encoder for one dense, lexical, and multi-vector result."""

    def __init__(self) -> None:
        self._loaded: _LoadedEncoder | None = None

    def meta(self) -> ModelMeta:
        """Return the identity and status of the legacy ONNX encoder."""
        return ModelMeta(
            name=_MODEL_NAME,
            version=_MODEL_VERSION,
            description="BGE-M3 supporting dense retrieval, lexical matching and multi-vector interaction (ColBERT).",
            tags={
                "domain": "nlp",
                "backend": "onnxruntime",
                "framework": "onnx",
            },
            deprecated=True,
        )

    def load(
        self,
        artifact_path: str,
        compute_type: str = "default",
        device: str = "auto",
    ) -> None:
        """Publish a new tokenizer and session only after both are ready.

        Files absent from the trusted artifact directory are resolved from the
        pinned tokenizer or ONNX revision. The prior encoder remains ready if
        validation or initialization fails.

        Raises:
            ModelLoadError: The selected artifacts or ONNX provider are unusable.
        """
        try:
            from huggingface_hub import hf_hub_download
            from tokenizers import Tokenizer

            root = Path(artifact_path)
            file_names = _model_files(compute_type)
            tokenizer_dir = root / "tokenizer"
            tokenizer_path = tokenizer_dir / "tokenizer.json"
            if not tokenizer_path.exists():
                tokenizer_path = Path(
                    hf_hub_download(
                        repo_id=_TOKENIZER_REPO,
                        revision=_TOKENIZER_REVISION,
                        filename="tokenizer.json",
                        local_dir=str(tokenizer_dir),
                    )
                )
            _require_artifact_file(
                tokenizer_path, "Tokenizer", _MAX_TOKENIZER_BYTES
            )

            for file_name in file_names:
                local_file = root / file_name
                if not local_file.exists():
                    hf_hub_download(
                        repo_id=_ONNX_REPO,
                        revision=_ONNX_REVISION,
                        filename=file_name,
                        local_dir=artifact_path,
                    )
                _require_artifact_file(
                    local_file, "ONNX artifact", _MAX_ONNX_FILE_BYTES
                )

            tokenizer = Tokenizer.from_file(str(tokenizer_path))
            special_tokens = _configure_tokenizer(tokenizer)
            session = create_session(root / file_names[0], device=device)
            input_names = _input_names(session)
            providers = tuple(session.get_providers())
            if not session.get_outputs():
                raise _TensorContractError(
                    "ONNX model has no declared outputs."
                )
        except (ValueError, ImportError) as exc:
            raise ModelLoadError(_MODEL_NAME, str(exc)) from exc
        except Exception as exc:
            raise ModelLoadError(
                _MODEL_NAME, "Cannot load BGE-M3 artifacts."
            ) from exc

        self._loaded = _LoadedEncoder(
            session, tokenizer, input_names, special_tokens
        )
        logger.info(
            "model_loaded",
            model_name=_MODEL_NAME,
            compute_type=compute_type,
            providers=providers,
        )

    def download(self, target_path: str, compute_type: str = "default") -> None:
        """Stage the tokenizer and selected ONNX files at their pinned revisions."""
        try:
            from huggingface_hub import hf_hub_download, snapshot_download

            file_names = _model_files(compute_type)
            snapshot_download(
                repo_id=_TOKENIZER_REPO,
                revision=_TOKENIZER_REVISION,
                local_dir=str(Path(target_path) / "tokenizer"),
                allow_patterns=[
                    "tokenizer.json",
                    "tokenizer_config.json",
                    "special_tokens_map.json",
                    "sentencepiece.bpe.model",
                ],
            )
            for file_name in file_names:
                hf_hub_download(
                    repo_id=_ONNX_REPO,
                    revision=_ONNX_REVISION,
                    filename=file_name,
                    local_dir=target_path,
                )
        except Exception as exc:
            raise ModelLoadError(
                _MODEL_NAME, "Cannot download BGE-M3 artifacts."
            ) from exc

    def cleanup(self) -> None:
        """Remove readiness while in-flight calls retain their encoder snapshot."""
        self._loaded = None
        logger.info("model_cleaned_up", model_name=_MODEL_NAME)

    def predict(self, request: PredictionRequest) -> PredictionResult:
        """Embed one text with an 8192-token limit and synchronous ONNX execution.

        The base Xenova export derives normalized vectors from hidden states and
        returns an empty sparse map. Three-head exports supply native vectors
        and lexical scores. These calls do not interrupt an active native run.

        Raises:
            ModelLoadError: The encoder is unavailable.
            SchemaValidationError: The request is not one bounded text string.
            RuntimeError: Tokenization, inference, or graph validation failed.
        """
        loaded = self._loaded
        if loaded is None:
            raise ModelLoadError(
                _MODEL_NAME,
                "Model is not loaded. Call load() before predict().",
            )
        text = request.features.get("text")
        if not isinstance(text, str) or not 1 <= len(text) <= _MAX_TEXT_LENGTH:
            raise SchemaValidationError(
                _MODEL_NAME,
                [
                    f"Feature 'text' must be a string of 1–{_MAX_TEXT_LENGTH} characters."
                ],
            )

        try:
            encoded, inputs = _encode(loaded, text)
            outputs = run_tensors(loaded.session, inputs)
            embedding = _embedding(outputs, encoded, loaded.special_tokens)
        except _TensorContractError as exc:
            raise RuntimeError(f"BGE-M3 inference failed: {exc}") from exc
        except Exception as exc:
            raise RuntimeError("BGE-M3 ONNX inference failed.") from exc

        return PredictionResult(
            model_name=_MODEL_NAME,
            model_version=_MODEL_VERSION,
            prediction=embedding,
            confidence=1.0,
        )

    @staticmethod
    def colbert_score(q_vec: _Tensor, d_vec: _Tensor) -> float:
        """Sum query token maxima over a non-empty document using bounded blocks.

        Vectors have a shared width of 1–1024 and at most 8192 rows. An empty
        query scores zero. Float16 inputs are promoted to float32 for reduction.

        Raises:
            ValueError: The matrices are incompatible or contain non-finite data.
        """
        query_shape = q_vec.shape
        document_shape = d_vec.shape
        if (
            len(query_shape) != 2
            or len(document_shape) != 2
            or query_shape[1] != document_shape[1]
            or not 1 <= query_shape[1] <= _MAX_VECTOR_DIMENSION
            or query_shape[0] > _MAX_TOKENS
            or not 1 <= document_shape[0] <= _MAX_TOKENS
        ):
            raise ValueError(
                "ColBERT scoring requires compatible token matrices."
            )

        row_count = query_shape[0]
        query = _float_tensor(q_vec, "query vectors")
        document = _float_tensor(d_vec, "document vectors")
        dtype = (
            np.float64
            if np.float64 in (query.dtype, document.dtype)
            else np.float32
        )
        query = np.asarray(query, dtype=dtype)
        transposed = np.asarray(document, dtype=dtype).T
        maxima = np.empty(row_count, dtype=dtype)
        for start in range(0, row_count, _SIMILARITY_BLOCK_ROWS):
            block = slice(start, start + _SIMILARITY_BLOCK_ROWS)
            maxima[block] = (query[block] @ transposed).max(axis=1)
        return float(np.sum(maxima))

    def input_schema(self) -> ModelSchema:
        """Expose the same single-text limit enforced before tokenization."""
        return {
            "type": "object",
            "required": ["text"],
            "properties": {
                "text": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": _MAX_TEXT_LENGTH,
                    "description": "Text to embed.",
                },
            },
        }

    def output_schema(self) -> ModelSchema:
        """Describe the dense, sparse, and token-vector outputs."""
        return {
            "type": "object",
            "properties": {
                "dense": {"type": "array", "items": {"type": "number"}},
                "sparse": {
                    "type": "object",
                    "additionalProperties": {"type": "number"},
                },
                "colbert": {
                    "type": "array",
                    "items": {"type": "array", "items": {"type": "number"}},
                },
            },
        }
