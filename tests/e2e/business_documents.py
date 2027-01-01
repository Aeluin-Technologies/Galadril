"""Exercise Scribe extraction on authenticated MIME parts and separately supplied Library files."""

import asyncio
import hashlib
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from importlib.metadata import version
from importlib.resources import files
from pathlib import Path

from galadril_plugins.utils.models import MailMessage
from galadril_plugins.utils.sync.envelope import attachment_bytes
from galadril_scribe.retrieval_contracts import TextUnit
from galadril_scribe.retrieval_models import PdfParser
from galadril_scribe.retrieval_ocr import LocalOcr
from pydantic import BaseModel, ConfigDict, Field


def private_batches(
    rows: Iterable[bytes], *, target: int = 16384
) -> Iterator[bytes]:
    """Group already admitted JSON records for one project without splitting or merging lines."""
    if not 1 <= target <= 65536:
        raise ValueError("Invalid private batch target")
    pending = bytearray()
    for row in rows:
        if not row or b"\n" in row or len(row) > 65536:
            raise ValueError("Invalid projected source line")
        if pending and len(pending) + 1 + len(row) > target:
            yield bytes(pending)
            pending.clear()
        if pending:
            pending.extend(b"\n")
        pending.extend(row)
    if pending:
        yield bytes(pending)


def projection_batches(
    rows: list[bytes], *, followup: bool = False
) -> tuple[bytes, ...]:
    """Balance two isolated workers at a record boundary, preserving receipt order.

    Fall back to the original streaming layout when a pair would exceed the
    existing 24 KiB projection target or the input fits in 16 KiB. Preserve
    the original streaming limit for the initial and supplemental passes.
    """
    fallback = 24576 if followup else 16384
    total = sum(map(len, rows)) + len(rows) - 1
    if len(rows) < 2 or not 16384 < total <= 2 * 24576 + 1:
        return tuple(private_batches(rows, target=fallback))

    prefix = -1
    best = total
    split = 0
    for index, row in enumerate(rows[:-1], 1):
        prefix += len(row) + 1
        largest = max(prefix, total - prefix - 1)
        if largest < best:
            best, split = largest, index
    if not split or best > 24576:
        return tuple(private_batches(rows, target=fallback))
    return tuple(private_batches(rows[:split], target=best)) + tuple(
        private_batches(rows[split:], target=best)
    )


def _profile() -> str:
    """Bind the extraction to Scribe's code and native parser releases."""
    source = files("galadril_scribe")
    digest = hashlib.sha256(b"galadril-public-extraction-v1")
    for name in (
        "retrieval",
        "retrieval_contracts",
        "retrieval_models",
        "retrieval_ocr",
    ):
        digest.update(
            hashlib.sha256(source.joinpath(name + ".py").read_bytes()).digest()
        )
    for dependency in ("rapidocr", "onnxruntime", "pypdfium2", "pillow"):
        digest.update(f"{dependency}={version(dependency)}\n".encode())
    return digest.hexdigest()


class CachedFile(BaseModel):
    """Reusable text spans never include identities, filenames or authorization."""

    model_config = ConfigDict(
        strict=True, extra="forbid", frozen=True, hide_input_in_errors=True
    )
    mime: str = Field(min_length=1, max_length=128)
    units: tuple[TextUnit, ...] = Field(
        min_length=1, max_length=2048, repr=False
    )


class ExtractionCache(BaseModel):
    """Caller-pinned, single-corpus extraction. Never used as an authority for input selection."""

    model_config = ConfigDict(
        strict=True, extra="forbid", frozen=True, hide_input_in_errors=True
    )
    profile: str = Field(pattern=r"^[a-f0-9]{64}$")
    documents: dict[str, CachedFile] = Field(
        min_length=1, max_length=512, repr=False
    )
    ocr_pages: int = Field(ge=0)
    ocr_empty: int = Field(ge=0)

    @classmethod
    def load(cls, path: Path, expected_digest: str) -> "ExtractionCache":
        if (
            path.is_symlink()
            or not path.is_file()
            or path.stat().st_size > 64 * 1024 * 1024
        ):
            raise ValueError("Invalid extraction file")
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != expected_digest:
            raise ValueError("Changed extraction file")
        cache = cls.model_validate_json(data)
        if cache.profile != _profile() or cache.ocr_empty > cache.ocr_pages:
            raise ValueError("Incompatible extraction profile")
        return cache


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
    media: dict[str, str] = field(repr=False, default_factory=dict)
    reused_files: int = 0
    profile: str = field(default="", repr=False)

    def page_texts(
        self, selected: frozenset[tuple[str, int]]
    ) -> dict[tuple[str, int], str]:
        """Read only attested pages of the current owner's immutable extraction."""
        texts: dict[tuple[str, int], list[str]] = {}
        for digest in sorted({key for key, _ in selected}):
            for part in self.units.get(digest, ()):
                if part.page is not None and (digest, part.page) in selected:
                    texts.setdefault((digest, part.page), []).append(part.text)
        return {key: "\n".join(parts) for key, parts in texts.items()}

    def verify_inputs(self, documents: dict[str, bytes]) -> None:
        """Rebind a follow-up to the original parser profile and Library bytes."""
        if self.profile != _profile():
            raise ValueError("Incompatible extraction profile")
        if self.library != {
            name: hashlib.sha256(raw).hexdigest()
            for name, raw in documents.items()
        }:
            raise ValueError("Changed Library sources")

    def save(self, path: Path) -> str:
        """Write a private, immutable snapshot from a cold run only."""
        if self.reused_files:
            raise ValueError("A replay cannot produce a fresh extraction")
        if self.profile != _profile():
            raise ValueError("Incompatible extraction profile")
        payload = (
            ExtractionCache(
                profile=self.profile,
                documents={
                    key: CachedFile(mime=self.media[key], units=group)
                    for key, group in self.units.items()
                },
                ocr_pages=self.ocr_pages,
                ocr_empty=self.ocr_empty,
            )
            .model_dump_json()
            .encode()
        )
        with path.open("xb") as stream:
            path.chmod(0o600)
            stream.write(payload)
        return hashlib.sha256(payload).hexdigest()

    @classmethod
    async def build(
        cls,
        mail: list[tuple[str, MailMessage]],
        documents: dict[str, bytes],
        *,
        cache: ExtractionCache | None = None,
    ) -> "DocumentIndex":
        """Deduplicate by validated content while preserving every source occurrence."""
        profile = _profile()
        if cache is not None and cache.profile != profile:
            raise ValueError("Incompatible extraction profile")
        ocr = MeasuredOcr()
        parser = PdfParser(ocr=ocr)
        units: dict[str, tuple[TextUnit, ...]] = {}
        parts: dict[str, tuple[str, ...]] = {}
        library: dict[str, str] = {}

        media: dict[str, str] = {}

        async def extract(content: bytes, mime: str) -> str:
            digest = hashlib.sha256(content).hexdigest()
            if media.setdefault(digest, mime) != mime:
                raise ValueError("Conflicting document formats")
            if digest not in units:
                if cache is None:
                    async with asyncio.timeout(90):
                        units[digest] = await parser.parse(content, mime)
                else:
                    entry = cache.documents.get(digest)
                    if entry is None or entry.mime != mime:
                        raise ValueError("Document absent or changed")
                    units[digest] = entry.units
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
        if cache is not None and cache.documents.keys() != units.keys():
            raise ValueError("Snapshot contains unauthorized sources")
        return cls(
            units,
            parts,
            library,
            ocr.pages,
            ocr.empty,
            media,
            len(units) if cache else 0,
            profile,
        )
