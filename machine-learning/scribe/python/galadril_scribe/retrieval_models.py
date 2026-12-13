"""Local native models are loaded lazily and serialized outside the event loop."""

import asyncio
import base64
import hashlib
import io
import threading
from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING, Literal, Protocol

from galadril_pipeline.embedding_profiles import Encoder
from pydantic import BaseModel, ConfigDict, Field, FiniteFloat
from structlog.stdlib import get_logger

from galadril_scribe.model_residency import ModelResidency
from galadril_scribe.retrieval import structural_chunks
from galadril_scribe.retrieval_contracts import (
    EmbeddedTexts,
    Embedder,
    EmbedTexts,
    TextUnit,
)

if TYPE_CHECKING:
    from galadril_inference.models.embedding.qwen_vl import QwenObservation
    from PIL import Image


_pdf_lock = threading.Lock()
_log = get_logger(__name__)
_TASK = "Given a question, retrieve passages that contain evidence answering the question."
_IMAGE_FORMATS = {
    "image/png": "PNG",
    "image/jpeg": "JPEG",
    "image/webp": "WEBP",
}


async def run_owned_native[Result](operation: Callable[[], Result]) -> Result:
    """Keep admission until native work finishes, including repeated cancellation."""
    worker = asyncio.create_task(asyncio.to_thread(operation))
    try:
        return await asyncio.shield(worker)
    except asyncio.CancelledError:
        while not worker.done():
            try:
                # Waiting for completion leaves the native outcome untouched.
                await asyncio.wait((worker,))
            except asyncio.CancelledError:
                continue

        if not worker.cancelled() and isinstance(
            error := worker.exception(), Exception
        ):
            _log.warning(
                "documents.native_work_failed_after_cancellation",
                error_type=type(error).__name__,
            )
        raise


class _Embedding(BaseModel):
    model_config = ConfigDict(extra="ignore")
    embedding: tuple[FiniteFloat, ...] = Field(min_length=1, max_length=4096)
    profile_id: str = Field(pattern=r"^[a-f0-9]{64}$")


class _Scores(BaseModel):
    model_config = ConfigDict(extra="ignore")
    scores: tuple[FiniteFloat, ...] = Field(max_length=32)


class ProfiledEmbeddings:
    """Route by an operator-configured execution ID without fallback on misses."""

    __slots__ = ("_legacy", "_encoders")

    def __init__(
        self, legacy: Embedder, encoders: Mapping[str, Embedder]
    ) -> None:
        self._legacy = legacy
        self._encoders = dict(encoders)

    async def embed(self, request: EmbedTexts) -> EmbeddedTexts:
        """Reserve the legacy document adapter for unpinned operations."""
        if request.execution_id is None:
            return await self._legacy.embed(request)
        adapter = self._encoders.get(request.execution_id)
        if adapter is None:
            raise ValueError("Embedding execution unavailable")
        return await adapter.embed(request)


def observed_encoder(facts: "QwenObservation") -> Encoder:
    """Describe the loaded Qwen adapter without trusting deployment labels."""
    return Encoder.observe(
        model=facts.model,
        revision=facts.revision,
        artifact_sha256=facts.artifact_sha256,
        modalities=("image", "text"),
        preprocessing=facts.processor,
        tokenizer=facts.tokenizer,
        pooling="last-active-token-mrl-v1",
        normalization="l2",
        instruction=facts.instruction,
        parameters={
            "dimensions": str(facts.dimensions),
            "precision": facts.precision,
            "max_length": str(facts.max_length),
            "min_pixels": str(facts.min_pixels),
            "max_pixels": str(facts.max_pixels),
            "thumbnail": str(facts.thumbnail),
            "template": "system-user-generation-v1",
            "image_mode": "RGB",
            "image_processor": facts.image_processor,
            "transformers": facts.transformers_version,
            "torch": facts.torch_version,
            "padding": "right",
            "attention": "sdpa",
            "truncation": "disabled",
        },
    )


class LocalEmbeddings:
    __slots__ = ("path", "_model", "_residency")

    def __init__(
        self,
        path: str,
        *,
        compute_type: Literal["bf16", "int8"] = "bf16",
        dimensions: int = 1024,
        instruction: str | None = None,
        residency: ModelResidency | None = None,
    ) -> None:
        from galadril_inference.models.embedding.qwen_vl import (
            Qwen3VLEmbeddingModel,
        )

        self.path = path
        self._model = Qwen3VLEmbeddingModel(
            compute_type=compute_type,
            dimensions=dimensions,
            instruction=instruction,
        )
        self._residency = residency or ModelResidency()

    def _embed(self, request: EmbedTexts) -> EmbeddedTexts:
        try:
            images = tuple(
                base64.b64decode(image, validate=True)
                if image is not None
                else None
                for image in request.images
            )
        except ValueError:
            raise ValueError("Invalid visual embedding encoding") from None

        observed: Encoder | None = None
        vectors: list[tuple[float, ...]] = []
        for text, image in zip(
            request.texts, images or (None,) * len(request.texts), strict=True
        ):
            with self._residency.use(
                self, self._model.cleanup, interactive=request.query
            ):
                self._model.load(self.path)
                if request.execution_id is not None:
                    observed = observed_encoder(self._model.observation)
                    if observed.execution_id != request.execution_id:
                        raise ValueError("Loaded embedding execution mismatch")
                vectors.append(
                    self._model.embed(text, query=request.query, image=image)
                )
                if (
                    observed is not None
                    and observed_encoder(self._model.observation) != observed
                ):
                    raise ValueError("Embedding execution changed")
        return EmbeddedTexts(
            profile_id=self._model.profile_id
            if observed is None
            else observed.execution_id,
            encoder=observed,
            vectors=tuple(vectors),
        )

    async def embed(self, request: EmbedTexts) -> EmbeddedTexts:
        return await run_owned_native(lambda: self._embed(request))


class LegacyTextEmbeddings:
    """Reproduce historical cached benchmarks without mixing vector spaces."""

    __slots__ = ("path", "_model", "_lock")

    def __init__(self, path: str) -> None:
        from galadril_inference.models.embedding.qwen3 import (
            Qwen3EmbeddingModel,
        )

        self.path = path
        self._model = Qwen3EmbeddingModel()
        self._lock = threading.Lock()

    def _embed(self, request: EmbedTexts) -> EmbeddedTexts:
        from galadril_inference.common.types import PredictionRequest

        if any(request.images):
            raise ValueError("Historical text profiles do not support images")
        with self._lock:
            self._model.load(
                self.path,
                model_tier="0.6b",
                compute_type="q8_0",
                n_gpu_layers=0,
                n_ctx=8192,
            )
            results = tuple(
                _Embedding.model_validate(
                    self._model.predict(
                        PredictionRequest(
                            model_name="qwen_embedding",
                            features={
                                "text": text,
                                "task": _TASK if request.query else None,
                                "dimensions": 1024,
                            },
                        )
                    ).prediction
                )
                for text in request.texts
            )
            profile = hashlib.sha256(
                f"document-v1:{results[0].profile_id}:{_TASK}".encode()
            ).hexdigest()
            if any(
                item.profile_id != results[0].profile_id for item in results
            ):
                raise ValueError("Embedding profile changed")
            return EmbeddedTexts(
                profile_id=profile,
                vectors=tuple(item.embedding for item in results),
            )

    async def embed(self, request: EmbedTexts) -> EmbeddedTexts:
        return await run_owned_native(lambda: self._embed(request))


class LocalReranker:
    __slots__ = ("path", "_model", "_residency", "_name")

    def __init__(
        self,
        path: str,
        *,
        backend: Literal["bge", "qwen"] = "bge",
        residency: ModelResidency | None = None,
    ) -> None:
        from galadril_inference.models.qwen_reranking import QwenRerankerModel
        from galadril_inference.models.reranking import BgeRerankerModel

        self.path = path
        self._name = (
            "qwen3_reranker" if backend == "qwen" else "bge_reranker_v2_m3"
        )
        self._model = (
            QwenRerankerModel() if backend == "qwen" else BgeRerankerModel()
        )
        self._residency = residency or ModelResidency()

    @property
    def profile_id(self) -> str:
        return self._model.profile_id

    def _scores(
        self, query: str, documents: tuple[str, ...]
    ) -> tuple[float, ...]:
        from galadril_inference.common.types import PredictionRequest

        with self._residency.use(self, self._model.cleanup, interactive=True):
            self._model.load(self.path)
            return tuple(
                _Scores.model_validate(
                    self._model.predict(
                        PredictionRequest(
                            model_name=self._name,
                            features={"query": query, "documents": documents},
                        )
                    ).prediction
                ).scores
            )

    async def scores(
        self, query: str, documents: tuple[str, ...]
    ) -> tuple[float, ...]:
        return await asyncio.to_thread(self._scores, query, documents)


class Ocr(Protocol):
    def read(self, image: bytes) -> str: ...


def _ocr_png(image: "Image.Image") -> bytes:
    """Encode the current frame at the OCR adapter's bounded RGB resolution."""
    image.thumbnail((1600, 1600))
    with io.BytesIO() as output, image.convert("RGB") as rgb:
        rgb.save(output, format="PNG")
        return output.getvalue()


class PdfParser:
    __slots__ = ("_ocr",)

    def __init__(self, *, ocr: Ocr | None = None) -> None:
        self._ocr = ocr

    def _image_text(self, content: bytes, image_format: str) -> str:
        from PIL import Image

        if self._ocr is None:
            raise ValueError("Local OCR is not configured")
        try:
            with Image.open(
                io.BytesIO(content), formats=(image_format,)
            ) as image:
                if image.width * image.height > 16_000_000:
                    raise ValueError("Image pixel budget exceeded")
                png = _ocr_png(image)
        except (OSError, Image.DecompressionBombError):
            raise ValueError("Image decoding rejected") from None
        return self._ocr.read(png)

    def _parse(self, content: bytes, mime: str) -> tuple[TextUnit, ...]:
        import pypdfium2

        image_format = _IMAGE_FORMATS.get(mime)
        if image_format is not None:
            return tuple(
                TextUnit(
                    ordinal=index,
                    text=chunk.text,
                    start=chunk.start,
                    end=chunk.end,
                    page=1,
                )
                for index, chunk in enumerate(
                    structural_chunks(
                        self._image_text(content, image_format) or "[Image]"
                    )
                )
            )
        if mime != "application/pdf" or not content.startswith(b"%PDF-"):
            raise ValueError("Unsupported document format")
        units: list[TextUnit] = []
        remaining = 1048576
        # Serialize native PDFium calls; OCR never owns the global PDFium lock.
        with _pdf_lock:
            document = pypdfium2.PdfDocument(content)
            page_count = len(document)
        try:
            if page_count > 256:
                raise ValueError("PDF page budget exceeded")
            for index in range(page_count):
                image_content: bytes | None = None
                with _pdf_lock:
                    page = document.get_page(index)
                    try:
                        textpage = page.get_textpage()
                        try:
                            if textpage.count_chars() > remaining:
                                raise ValueError("PDF text budget exceeded")
                            text = textpage.get_text_range()
                        finally:
                            textpage.close()
                        if not text.strip():
                            width, height = page.get_size()
                            if width <= 0 or height <= 0:
                                raise ValueError("Invalid PDF page size")
                            bitmap = page.render(
                                scale=min(2.0, 1600 / max(width, height))
                            )
                            try:
                                with bitmap.to_pil() as image:
                                    image_content = _ocr_png(image)
                            finally:
                                bitmap.close()
                    finally:
                        page.close()
                if image_content is not None:
                    if self._ocr is None:
                        raise ValueError("Local OCR is not configured")
                    text = self._ocr.read(image_content)
                remaining -= len(text.encode())
                if remaining < 0:
                    raise ValueError("PDF text budget exceeded")
                for chunk in structural_chunks(text):
                    units.append(
                        TextUnit(
                            ordinal=len(units),
                            text=chunk.text,
                            start=chunk.start,
                            end=chunk.end,
                            page=index + 1,
                        )
                    )
                if len(units) > 2048:
                    raise ValueError("PDF chunk budget exceeded")
        finally:
            with _pdf_lock:
                document.close()
        return tuple(units)

    async def parse(self, content: bytes, mime: str) -> tuple[TextUnit, ...]:
        return await run_owned_native(lambda: self._parse(content, mime))
