"""Project original texts in a credential-free process before chat inference."""

import base64
import contextlib
import resource
import sys
from importlib import import_module
from pathlib import Path
from typing import Annotated, Literal, Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from galadril_scribe.private_names import project_windows
from galadril_scribe.redaction_contracts import (
    MAX_DOCUMENT_BYTES,
    MAX_WIRE_BYTES,
    PRIVATE_BATCH,
    PRIVATE_RESULT,
    PrivateBatch,
)

_MAX_CHARS = 192 * 1024
_MAX_SOURCE_CHARS = 65536


@runtime_checkable
class _GlinerLoader(Protocol):
    def from_pretrained(
        self,
        model_id: str,
        *,
        local_files_only: bool,
        map_location: str,
        strict: bool,
        low_cpu_mem_usage: bool,
    ) -> object: ...


@runtime_checkable
class _EntityModel(Protocol):
    def eval(self) -> object: ...
    def predict_entities(
        self, text: str, labels: list[str], *, threshold: float
    ) -> object: ...


@runtime_checkable
class _WindowModel(Protocol):
    def inference(
        self,
        texts: list[str],
        labels: list[str],
        *,
        threshold: float,
        batch_size: int,
    ) -> object: ...


class _PersonPrediction(BaseModel):
    model_config = ConfigDict(
        strict=True, hide_input_in_errors=True, frozen=True
    )

    start: int = Field(ge=0)
    end: int = Field(gt=0)
    text: str
    label: Literal["person"]


_PERSON_PREDICTIONS = TypeAdapter(
    Annotated[list[_PersonPrediction], Field(max_length=1024)]
)


def _load_model(directory: Path) -> _EntityModel:
    """Bind the pinned GLiNER loader to the deployment-owned CPU assets."""
    wheel = Path(__file__).with_name("private_gliner.whl")
    if wheel.is_file():
        sys.path.insert(0, str(wheel))
    loader: object = getattr(import_module("gliner"), "GLiNER", None)
    if not isinstance(loader, _GlinerLoader):
        raise ValueError("Private model loader is unavailable")

    model = loader.from_pretrained(
        str(directory),
        local_files_only=True,
        map_location="cpu",
        strict=True,
        low_cpu_mem_usage=True,
    )
    if not isinstance(model, _EntityModel):
        raise ValueError("Private detector is unavailable")
    model.eval()
    return model


def _detect(model: _EntityModel, window: str) -> list[tuple[int, int]]:
    """Accept only person predictions that identify a slice of this window."""
    return _spans(
        window, model.predict_entities(window, ["person"], threshold=0.7)
    )


def _spans(window: str, raw: object) -> list[tuple[int, int]]:
    predictions = _PERSON_PREDICTIONS.validate_python(raw, strict=True)
    spans: list[tuple[int, int]] = []
    for prediction in predictions:
        start, end = prediction.start, prediction.end
        if not (
            start < end <= len(window) and window[start:end] == prediction.text
        ):
            raise ValueError("Private detector span is invalid")
        spans.append((start, end))
    return spans


_WINDOW_ROWS = TypeAdapter(Annotated[list[object], Field(max_length=4)])


def project_page(model: _EntityModel, page: str) -> str:
    """Validate each batch against this page before any output leaves the worker.

    Single-window adapters retain their original contract. A failed batched
    detector never falls back to partially projected or unmasked text.
    """

    def detect(windows: list[str]) -> list[list[tuple[int, int]]]:
        if len(windows) == 1 or not isinstance(model, _WindowModel):
            return [_detect(model, window) for window in windows]
        rows = _WINDOW_ROWS.validate_python(
            model.inference(
                list(windows),
                ["person"],
                threshold=0.7,
                batch_size=len(windows),
            ),
            strict=True,
        )
        return [
            _spans(window, row)
            for window, row in zip(windows, rows, strict=True)
        ]

    return project_windows(page, detect)


def _extract(value: str, remaining: int) -> str:
    import pypdfium2 as pdfium

    if remaining <= 0:
        raise ValueError("Private PDF text limit")
    data = base64.b64decode(value, validate=True)
    if not data.startswith(b"%PDF-") or len(data) > MAX_DOCUMENT_BYTES:
        raise ValueError("Private PDF exceeds limits")
    pages: list[str] = []
    with pdfium.PdfDocument(data) as document:
        page_count = len(document)
        if not 1 <= page_count <= 128:
            raise ValueError("Private PDF page limit")
        for index in range(page_count):
            if index:
                remaining -= 1
            page = document[index]
            with (
                contextlib.closing(page),
                contextlib.closing(page.get_textpage()) as text,
            ):
                if not 0 <= text.count_chars() <= remaining:
                    raise ValueError("Private PDF text limit")
                content = text.get_text_range().replace("\f", " ")
                remaining -= len(content)
                if remaining < 0:
                    raise ValueError("Private PDF text limit")
                pages.append(content)
    if not any(page.strip() for page in pages):
        raise ValueError("Private PDF requires a readable text layer")
    return "\f".join(pages)


def read_private_sources(batch: PrivateBatch) -> list[str]:
    """Decode admitted PDF sources and preserve original batch ordering.

    Args:
        batch: Validated text and encoded PDF entries in request order.

    Returns:
        Source texts with PDF pages separated by form feeds.

    Raises:
        ValueError: A source exceeds its PDF, text, or remaining batch budget.
    """
    remaining = _MAX_CHARS
    sources: list[str] = []
    for kind, value in batch:
        limit = min(remaining, _MAX_SOURCE_CHARS)
        source = value if kind == "text" else _extract(value, limit)
        length = len(source)
        if length > limit:
            raise ValueError("Private input exceeds text limit")
        remaining -= length
        sources.append(source)
    return sources


def _limit() -> None:
    if sys.platform != "linux":
        raise ValueError("Private worker requires Linux resource limits")
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    for limit, maximum in (
        (resource.RLIMIT_CPU, 100),
        (resource.RLIMIT_AS, 5 * 1024**3),
    ):
        _, hard = resource.getrlimit(limit)
        ceiling = (
            maximum if hard == resource.RLIM_INFINITY else min(maximum, hard)
        )
        resource.setrlimit(limit, (ceiling, ceiling))


def main() -> None:
    try:
        _limit()
        directory = Path.cwd()
        with contextlib.redirect_stdout(sys.stderr):
            import torch

            torch.set_num_threads(1)
            torch.set_num_interop_threads(1)
            model = _load_model(directory)

            # Torch needs temporary files during import, before private input is read.
            resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))
            payload = sys.stdin.buffer.read(MAX_WIRE_BYTES + 1)
            if len(payload) > MAX_WIRE_BYTES:
                raise ValueError("Private input exceeds limit")
            batch = PRIVATE_BATCH.validate_json(payload)
            del payload
            sources = read_private_sources(batch)
            del batch

            with torch.inference_mode():
                result = tuple(
                    "\f".join(
                        project_page(model, page) for page in text.split("\f")
                    )
                    for text in sources
                )
        validated = PRIVATE_RESULT.validate_python(result, strict=True)
        sys.stdout.buffer.write(PRIVATE_RESULT.dump_json(validated))
    except Exception:
        sys.exit(1)


if __name__ == "__main__":
    main()
