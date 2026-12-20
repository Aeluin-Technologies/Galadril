"""Pinned Qwen3-VL embeddings use trained last-token pooling for text and pixels."""

from __future__ import annotations

import hashlib
import io
from collections import OrderedDict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from importlib import import_module
from pathlib import Path
from typing import TYPE_CHECKING, Protocol, TypeGuard, runtime_checkable

from structlog.stdlib import get_logger

from galadril_inference.models.embedding.artifact import ModelArtifact

if TYPE_CHECKING:
    import torch
    from PIL.Image import Image as PillowImage

_REPO = "Qwen/Qwen3-VL-Embedding-2B"
_REVISION = "9f2f7e710d6d81056aa5c0a4f04764fec6bb7bda"
_INSTRUCTION = "Represent the user's input."
_MAX_LENGTH = 8192
_MAX_PIXELS = 262144
_MIN_PIXELS = 4096
_THUMBNAIL = 512
_log = get_logger(__name__)


@runtime_checkable
class Encoded(Protocol):
    """Expose the native encoder output consumed by the pooling contract."""

    last_hidden_state: object


@runtime_checkable
class Encoder(Protocol):
    """Provide one Transformers multimodal backbone."""

    device: object
    dtype: object

    def eval(self) -> object: ...
    def __call__(self, **inputs: object) -> object: ...


@runtime_checkable
class _Quantized(Protocol):
    is_quantized: bool


@runtime_checkable
class _Tokenizer(Protocol):
    padding_side: str


@runtime_checkable
class Processor(Protocol):
    """Render the chat template and create tensors for the encoder."""

    tokenizer: object
    image_processor: object

    def apply_chat_template(
        self, messages: list[dict[str, object]], **options: object
    ) -> object: ...

    def __call__(self, **inputs: object) -> object: ...


@runtime_checkable
class _PretrainedLoader(Protocol):
    def from_pretrained(self, artifact: str, **options: object) -> object: ...


@runtime_checkable
class _Int8Quantization(Protocol):
    def Int8WeightOnlyConfig(self, *, version: int) -> object: ...


class _HostVector(Protocol):
    def tolist(self) -> object: ...


@dataclass(frozen=True, slots=True)
class _Runtime:
    encoder: Encoder
    processor: Processor
    artifact: ModelArtifact


@dataclass(frozen=True, slots=True)
class QwenObservation:
    """Native execution facts measured independently of any selected profile."""

    model: str
    revision: str
    artifact_sha256: str
    processor: str
    image_processor: str
    transformers_version: str
    torch_version: str
    tokenizer: str
    precision: str
    dimensions: int
    instruction: str
    max_length: int = _MAX_LENGTH
    max_pixels: int = _MAX_PIXELS
    min_pixels: int = _MIN_PIXELS
    thumbnail: int = _THUMBNAIL


def _load_native(loader: object, artifact: str, **options: object) -> object:
    if not isinstance(loader, _PretrainedLoader):
        raise TypeError("Transformers does not provide a Qwen3-VL loader.")
    return loader.from_pretrained(artifact, **options)


def _is_mapping(value: object) -> TypeGuard[Mapping[object, object]]:
    return isinstance(value, Mapping)


def _is_load_pair(value: object) -> TypeGuard[tuple[object, ...]]:
    return isinstance(value, tuple)


def _is_component_list(value: object) -> TypeGuard[Sequence[object]]:
    return isinstance(value, list)


def _host_components(vector: _HostVector) -> tuple[float, ...]:
    values = vector.tolist()
    if not _is_component_list(values):
        raise TypeError("Qwen3-VL must return a flat floating-point embedding.")

    result: list[float] = []
    for value in values:
        if not isinstance(value, float):
            raise TypeError("Qwen3-VL must return floating-point components.")
        result.append(value)
    return tuple(result)


class Qwen3VLEmbeddingModel:
    __slots__ = (
        "_dimensions",
        "_instruction",
        "_runtime",
        "_compute_type",
        "_cache",
    )

    def __init__(
        self,
        *,
        dimensions: int = 1024,
        compute_type: str = "bf16",
        private_cache: bool = False,
        instruction: str | None = None,
    ) -> None:
        """Enable vector reuse only for a model owned by one private caller."""
        if not 64 <= dimensions <= 2048:
            raise ValueError("Unsupported Qwen3-VL embedding dimension")
        if instruction is None:
            instruction = _INSTRUCTION
        if not instruction.strip() or len(instruction.encode()) > 4096:
            raise ValueError("Invalid embedding instruction")
        self._instruction = instruction
        self._dimensions = dimensions
        if compute_type not in {"bf16", "int8"}:
            raise ValueError("Unsupported Qwen3-VL compute type")
        self._compute_type = compute_type
        self._cache: OrderedDict[bytes, tuple[float, ...]] | None = (
            OrderedDict() if private_cache else None
        )
        self._runtime: _Runtime | None = None

    @property
    def dimensions(self) -> int:
        """Keep the MRL output width fixed for the lifetime of the model."""
        return self._dimensions

    @property
    def instruction(self) -> str:
        """The fixed instruction supplied to the chat template."""
        return self._instruction

    @property
    def precision(self) -> str:
        """Identify the native computation path including the quantization scheme."""
        return "int8-fp32-v2" if self._compute_type == "int8" else "bf16"

    @property
    def observation(self) -> QwenObservation:
        """Return a receipt only for a currently resident, intact checkpoint."""
        runtime = self._runtime
        if runtime is None:
            raise ValueError("Qwen3-VL embeddings are not loaded")
        import torch
        import transformers

        runtime.artifact.verify()
        quantized = (
            isinstance(runtime.encoder, _Quantized)
            and runtime.encoder.is_quantized
        )
        if quantized != (
            self._compute_type == "int8"
        ) or runtime.encoder.dtype != (
            torch.float32 if quantized else torch.bfloat16
        ):
            raise ValueError("Unexpected embedding precision")
        tokenizer = runtime.processor.tokenizer
        if (
            not isinstance(tokenizer, _Tokenizer)
            or tokenizer.padding_side != "right"
            or runtime.processor.image_processor is None
        ):
            raise ValueError("Unexpected embedding preprocessing")
        return QwenObservation(
            model=_REPO,
            revision=_REVISION,
            artifact_sha256=runtime.artifact.sha256,
            processor=type(runtime.processor).__qualname__,
            tokenizer=type(tokenizer).__qualname__,
            image_processor=type(
                runtime.processor.image_processor
            ).__qualname__,
            torch_version=str(torch.__version__),
            transformers_version=transformers.__version__,
            precision=self.precision,
            dimensions=self.dimensions,
            instruction=self.instruction,
        )

    @property
    def profile_id(self) -> str:
        """Identify compatible vectors without mixing precision profiles."""
        return hashlib.sha256(
            f"{_REPO}:{_REVISION}:{self.precision}:{self.dimensions}:{_MAX_LENGTH}:{_MAX_PIXELS}:{self.instruction}:last-token:mrl-l2:v1".encode()
        ).hexdigest()

    def load(self, path: str, *, local_snapshot: bool = False) -> None:
        """Load the backbone directly; no generative head or remote Python is needed."""
        if self._runtime is not None:
            return
        import torch
        from huggingface_hub import snapshot_download
        from transformers import Qwen3VLModel, Qwen3VLProcessor

        options: dict[str, object] = {}
        if self._compute_type == "int8":
            from transformers import TorchAoConfig

            quantization = import_module("torchao.quantization")
            if not isinstance(quantization, _Int8Quantization):
                raise TypeError(
                    "TorchAO does not provide INT8 weight quantization."
                )
            options["quantization_config"] = TorchAoConfig(
                quantization.Int8WeightOnlyConfig(version=2)
            )

        snapshot = (
            path
            if local_snapshot
            else snapshot_download(
                repo_id=_REPO,
                revision=_REVISION,
                cache_dir=path,
                allow_patterns=[
                    "*.safetensors",
                    "*.json",
                    "*.jinja",
                    "merges.txt",
                    "tokenizer.model",
                ],
            )
        )
        artifact = ModelArtifact.measure(Path(snapshot))
        loaded = _load_native(
            Qwen3VLModel,
            snapshot,
            local_files_only=True,
            trust_remote_code=False,
            use_safetensors=True,
            # ARM CPUs without BF16 acceleration otherwise emulate vision kernels.
            dtype=torch.float32
            if self._compute_type == "int8"
            else torch.bfloat16,
            attn_implementation="sdpa",
            output_loading_info=True,
            **options,
        )
        if not _is_load_pair(loaded) or len(loaded) != 2:
            raise TypeError(
                "Qwen3-VL did not report checkpoint loading information."
            )
        encoder, loading = loaded
        if not isinstance(encoder, Encoder) or not _is_mapping(loading):
            raise TypeError("Qwen3-VL returned an incompatible backbone.")
        if any(
            loading.get(key)
            for key in (
                "missing_keys",
                "unexpected_keys",
                "mismatched_keys",
                "error_msgs",
            )
        ):
            raise ValueError(
                "Qwen3-VL checkpoint does not match the embedding backbone"
            )

        encoder.eval()
        processor = _load_native(
            Qwen3VLProcessor,
            snapshot,
            local_files_only=True,
            trust_remote_code=False,
            padding_side="right",
            min_pixels=_MIN_PIXELS,
            max_pixels=_MAX_PIXELS,
        )
        if not isinstance(processor, Processor) or processor.tokenizer is None:
            raise TypeError("Qwen3-VL returned an incompatible processor.")
        artifact.verify()
        self._runtime = _Runtime(encoder, processor, artifact)
        _log.info(
            "model.loaded",
            model=_REPO,
            revision=_REVISION,
            dimensions=self.dimensions,
            compute_type=self._compute_type,
        )

    def cleanup(self) -> None:
        """Release weights before another native model consumes the memory budget."""
        self._runtime = None
        if self._cache is not None:
            self._cache.clear()

    def embed(
        self, text: str, *, image: bytes | None = None, query: bool = False
    ) -> tuple[float, ...]:
        """Pool the final active token without silently truncating the context.

        Raises:
            ValueError: The model is unloaded or the request or output is invalid.
            TypeError: Transformers returned a value outside its native contract.
        """
        runtime = self._runtime
        if runtime is None:
            raise ValueError("Qwen3-VL embeddings are not loaded")
        if image is not None and (query or len(image) > 25 * 1024 * 1024):
            raise ValueError("Invalid visual embedding request")

        cache = self._cache
        key = None
        if cache is not None:
            encoded_text = text.encode()
            digest = hashlib.sha256(len(encoded_text).to_bytes(8, "big"))
            digest.update(encoded_text)
            digest.update(b"\x01" if query else b"\x00")
            if image is not None:
                digest.update(image)
            key = digest.digest()
            if cached := cache.get(key):
                cache.move_to_end(key)
                return cached

        decoded = None if image is None else self._prepare_image(image)
        try:
            content: list[dict[str, object]] = []
            if decoded is not None:
                content.append({"type": "image"})
            content.append({"type": "text", "text": text})
            messages: list[dict[str, object]] = [
                {
                    "role": "system",
                    "content": [{"type": "text", "text": self.instruction}],
                },
                {"role": "user", "content": content},
            ]
            input_tensors = self._prepare_inputs(runtime, messages, decoded)
            result = self._pool(runtime.encoder, input_tensors)
        finally:
            if decoded is not None:
                decoded.close()

        if cache is not None and key is not None:
            cache[key] = result
            if len(cache) > 128:
                cache.popitem(last=False)
        return result

    @staticmethod
    def _prepare_image(image: bytes) -> PillowImage:
        """Decode one allowed raster within the pixel and thumbnail budgets."""
        from PIL import Image

        try:
            with io.BytesIO(image) as payload, Image.open(payload) as decoded:
                if (
                    decoded.width * decoded.height > 16_000_000
                    or decoded.format not in {"PNG", "JPEG", "WEBP"}
                ):
                    raise ValueError("Image pixel budget or format rejected")
                decoded.thumbnail((_THUMBNAIL, _THUMBNAIL))
                return decoded.convert("RGB")
        except (OSError, Image.DecompressionBombError):
            raise ValueError("Image decoding rejected") from None

    @staticmethod
    def _prepare_inputs(
        runtime: _Runtime,
        messages: list[dict[str, object]],
        image: PillowImage | None,
    ) -> dict[str, torch.Tensor]:
        """Check token and mask alignment before sending tensors to the encoder."""
        import torch

        formatted = runtime.processor.apply_chat_template(
            messages, tokenize=False, add_generation_prompt=True
        )
        if not isinstance(formatted, str):
            raise TypeError("Qwen3-VL must render one chat prompt.")
        prepared = runtime.processor(
            text=[formatted],
            images=[image] if image is not None else None,
            padding=True,
            truncation=False,
            return_tensors="pt",
        )
        if not _is_mapping(prepared):
            raise TypeError(
                "Qwen3-VL preprocessing must return a tensor mapping."
            )

        token_ids = prepared.get("input_ids")
        mask = prepared.get("attention_mask")
        if (
            not isinstance(token_ids, torch.Tensor)
            or not isinstance(mask, torch.Tensor)
            or token_ids.ndim != 2
            or token_ids.shape[0] != 1
            or mask.shape != token_ids.shape
        ):
            raise ValueError(
                "Qwen3-VL must produce one aligned token and mask row."
            )
        if token_ids.shape[1] > _MAX_LENGTH:
            raise ValueError("Qwen3-VL embedding context exceeded")
        if not torch.all((mask == 0) | (mask == 1)):
            raise ValueError("Qwen3-VL attention masks must be binary.")
        if not torch.any(mask):
            raise ValueError(
                "Qwen3-VL embeddings require at least one active token."
            )

        device = runtime.encoder.device
        if not isinstance(device, torch.device):
            raise TypeError("Qwen3-VL encoder returned an invalid device.")
        inputs: dict[str, torch.Tensor] = {}
        for key, tensor in prepared.items():
            if not isinstance(key, str) or not isinstance(tensor, torch.Tensor):
                raise TypeError(
                    "Qwen3-VL preprocessing returned a non-tensor feature."
                )
            inputs[key] = tensor.to(device)
        return inputs

    def _pool(
        self, encoder: Encoder, inputs: dict[str, torch.Tensor]
    ) -> tuple[float, ...]:
        """Pool one trained hidden state and apply MRL truncation and L2 normalization."""
        import torch

        with torch.inference_mode():
            encoded = encoder(**inputs, use_cache=False)
            if not isinstance(encoded, Encoded):
                raise TypeError("Qwen3-VL did not return hidden states.")
            hidden = encoded.last_hidden_state
            mask = inputs["attention_mask"]
            if (
                not isinstance(hidden, torch.Tensor)
                or hidden.ndim != 3
                or hidden.shape[:2] != mask.shape
                or hidden.shape[2] < self.dimensions
            ):
                raise ValueError(
                    "Qwen3-VL hidden states do not align with the attention mask."
                )

            last = mask.shape[1] - mask.flip(dims=[1]).long().argmax(dim=1) - 1
            vector = hidden[0, last[0], : self.dimensions].float()
            norm = vector.square().sum().sqrt()
            if not torch.isfinite(norm) or norm <= 1e-12:
                raise ValueError("Invalid Qwen3-VL embedding output")
            return _host_components(
                torch.nn.functional.normalize(vector, p=2, dim=-1)
            )
