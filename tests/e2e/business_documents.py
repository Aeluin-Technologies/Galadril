"""Exercise Scribe extraction on authenticated MIME parts and separately supplied Library files."""

import asyncio
import hashlib
from dataclasses import dataclass, field

from galadril_plugins.utils.models import MailMessage
from galadril_plugins.utils.sync.envelope import attachment_bytes
from galadril_scribe.retrieval_contracts import TextUnit
from galadril_scribe.retrieval_models import PdfParser
from galadril_scribe.retrieval_ocr import LocalOcr


class MeasuredOcr:
    """Track actual CPU recognitions without recording text or image bytes in logs."""

    def __init__(self) -> None:
        self.engine = LocalOcr()
        self.pages = 0
        self.empty = 0

    def read(self, image: bytes) -> str:
        value = self.engine.read(image)
        self.pages += 1
        self.empty += int(not value.strip())
        return value


@dataclass(frozen=True)
class DocumentIndex:
    """Hold only a single principal's extraction within one live trial."""

    units: dict[str, tuple[TextUnit, ...]] = field(repr=False)
    parts: dict[str, tuple[str, ...]] = field(repr=False)
    library: dict[str, str] = field(repr=False)
    ocr_pages: int
    ocr_empty: int

    @classmethod
    async def build(
        cls, mail: list[tuple[str, MailMessage]], documents: dict[str, bytes]
    ) -> "DocumentIndex":
        """Deduplicate by validated content while preserving every source occurrence."""
        ocr = MeasuredOcr()
        parser = PdfParser(ocr=ocr)
        units: dict[str, tuple[TextUnit, ...]] = {}
        parts: dict[str, tuple[str, ...]] = {}
        library: dict[str, str] = {}

        async def extract(content: bytes, mime: str) -> str:
            digest = hashlib.sha256(content).hexdigest()
            if digest not in units:
                async with asyncio.timeout(90):
                    units[digest] = await parser.parse(content, mime)
            return digest

        for key, message in mail:
            references: list[str] = []
            for attachment in message.attachments:
                content, descriptor = attachment_bytes(attachment)
                references.append(await extract(content, descriptor.mime))
            parts[key] = tuple(references)
        for name, content in documents.items():
            mime = {".png": "image/png", ".pdf": "application/pdf"}[
                name[-4:].lower()
            ]
            library[name] = await extract(content, mime)
        return cls(units, parts, library, ocr.pages, ocr.empty)
