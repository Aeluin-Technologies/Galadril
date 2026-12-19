"""Local document parsing and native task cancellation."""

import asyncio
import io
import threading
from collections.abc import Callable
from typing import TYPE_CHECKING, Protocol

from structlog.stdlib import get_logger

from galadril_scribe.retrieval import structural_chunks
from galadril_scribe.retrieval_contracts import TextUnit

if TYPE_CHECKING:
    from PIL import Image


_pdf_lock = threading.Lock()
_log = get_logger(__name__)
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
