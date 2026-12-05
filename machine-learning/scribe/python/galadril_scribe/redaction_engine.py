"""Destructive redaction preserves unselected glyph positions and rejects unsupported PDFs."""

import base64
import ctypes
import io
import math
from collections import Counter
from collections.abc import Mapping, Sequence
from contextlib import closing
from dataclasses import dataclass
from typing import Literal, Protocol, runtime_checkable

import pypdfium2 as pdfium
import re2
from pdf_oxide import PdfDocument
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from galadril_scribe.redaction_contracts import (
    MAX_DOCUMENT_BYTES,
    MAX_MATCHES,
    MAX_TEXT_CHARS,
    RedactionInput,
    RedactionResult,
    RedactionRule,
)
from galadril_scribe.redaction_names import (
    EMAIL_PATTERN,
    PHONE_PATTERN,
    initial_alias,
    initials,
)
from galadril_scribe.redaction_pdf import (
    GlyphKey,
    Mask,
    character_text,
    remove_pdf_glyphs,
    require_handle,
    utf16_buffer,
)

_NAME_CONTINUATION = re2.compile(r"[\p{L}\p{M}\p{N}_'’\-]")
_MAX_PDF_PAGES = 128


def _whole_name(text: str, start: int, end: int) -> bool:
    return not (
        _NAME_CONTINUATION.fullmatch(text[max(start - 1, 0) : start])
        or _NAME_CONTINUATION.fullmatch(text[end : end + 1])
    )


@dataclass(frozen=True, slots=True)
class _Span:
    start: int
    end: int
    replacement: str
    whole_name: bool


def _find_spans(text: str, rules: tuple[RedactionRule, ...]) -> list[_Span]:
    if len(text) > MAX_TEXT_CHARS:
        raise ValueError("Text limit")
    spans: list[_Span] = []
    for rule in rules:
        pattern = (
            rule.pattern.get_secret_value() if rule.pattern is not None else ""
        )
        alias = None
        if rule.kind == "literal":
            alias = (
                initial_alias(pattern)
                if rule.replacement_mode == "initials"
                else None
            )
            pattern = re2.escape(pattern)
            if alias is not None:
                pattern = f"(?:{pattern}|({alias}))"
        elif rule.kind == "email":
            pattern = EMAIL_PATTERN
        elif rule.kind == "phone":
            pattern = PHONE_PATTERN
        options = re2.Options()
        options.case_sensitive = rule.case_sensitive
        options.max_mem = 8 * 1024 * 1024
        options.log_errors = False
        try:
            compiled = re2.compile(pattern, options=options)
        except re2.error:
            raise ValueError("Invalid redaction pattern") from None
        for match in compiled.finditer(text):
            start, end = match.span()
            whole_name = alias is not None and match.group(1) is not None
            if whole_name and not _whole_name(text, start, end):
                continue
            if start == end or len(spans) >= MAX_MATCHES:
                raise ValueError("Match limit or empty match")
            replacement = (
                initials(match.group(0))
                if rule.replacement_mode == "initials"
                else rule.replacement
            )
            spans.append(_Span(start, end, replacement, whole_name))
    spans.sort(key=lambda span: (span.start, span.end))
    result: list[_Span] = []
    previous = 0
    last: _Span | None = None
    for span in spans:
        if last is not None and (span.start, span.end, span.replacement) == (
            last.start,
            last.end,
            last.replacement,
        ):
            continue
        if span.start < previous:
            raise ValueError("Overlapping rules require review")
        result.append(span)
        previous = span.end
        last = span
    return result


def apply_rules(text: str, rules: tuple[RedactionRule, ...]) -> tuple[str, int]:
    spans = _find_spans(text, rules)
    parts: list[str] = []
    previous = 0
    for span in spans:
        parts.extend((text[previous : span.start], span.replacement))
        previous = span.end
    parts.append(text[previous:])
    return "".join(parts), len(spans)


@dataclass(frozen=True, slots=True)
class _Glyph:
    char: str
    x: float
    y: float
    width: float
    height: float
    size: float


def _glyph_text(glyphs: list[_Glyph]) -> tuple[str, list[_Glyph | None]]:
    parts: list[str] = []
    mapping: list[_Glyph | None] = []
    previous: _Glyph | None = None
    for glyph in glyphs:
        if (
            previous is not None
            and abs(glyph.y - previous.y) > max(glyph.size, previous.size) * 0.6
        ):
            parts.append("\n")
            mapping.append(None)
        parts.append(glyph.char)
        mapping.extend([glyph] * len(glyph.char))
        previous = glyph
    return "".join(parts), mapping


def _key(glyph: _Glyph) -> tuple[str, int, int]:
    return glyph.char, round(glyph.x * 10), round(glyph.y * 10)


def _glyphs(document: pdfium.PdfDocument, page: int) -> list[_Glyph]:
    result: list[_Glyph] = []
    with (
        closing(document[page]) as current,
        closing(current.get_textpage()) as text,
    ):
        handle = require_handle(text.raw)
        count = text.count_chars()
        if not 0 <= count <= MAX_TEXT_CHARS:
            raise ValueError("PDF text limit")
        for index in range(count):
            char = character_text(text, index)
            if char.isspace():
                previous = result[-1] if result else _Glyph("", 0, 0, 0, 1, 1)
                result.append(
                    _Glyph(
                        char,
                        previous.x + previous.width,
                        previous.y,
                        0,
                        previous.height,
                        previous.size,
                    )
                )
                continue
            x, y = ctypes.c_double(), ctypes.c_double()
            if not char.isprintable() or not pdfium.raw.FPDFText_GetCharOrigin(
                handle, index, x, y
            ):
                raise ValueError("Unsupported PDF character mapping")
            left, bottom, right, top = text.get_charbox(index, loose=True)
            size = pdfium.raw.FPDFText_GetFontSize(handle, index)
            if (
                not all(
                    math.isfinite(value)
                    for value in (
                        x.value,
                        y.value,
                        left,
                        bottom,
                        right,
                        top,
                        size,
                    )
                )
                or size <= 0
            ):
                raise ValueError("Invalid PDF geometry")
            result.append(
                _Glyph(
                    char,
                    x.value,
                    y.value,
                    max(0, right - x.value),
                    max(0.01, top - bottom),
                    size,
                )
            )
    return result


def _require_page_count(actual: int, expected: int) -> None:
    if actual != expected:
        raise ValueError("PDF page count changed")


def _counters(source: bytes, pages: int) -> list[Counter[tuple[str, int, int]]]:
    """Verify every page position against the admitted document shape."""
    with pdfium.PdfDocument(source) as document:
        _require_page_count(len(document), pages)
        return [
            Counter(
                _key(glyph)
                for glyph in _glyphs(document, page)
                if glyph.char.strip()
            )
            for page in range(pages)
        ]


@dataclass(frozen=True, slots=True)
class _Label:
    x: float
    y: float
    width: float
    size: float
    text: str


def _insert_label(
    document: pdfium.raw.FPDF_DOCUMENT,
    page: pdfium.raw.FPDF_PAGE,
    label: _Label,
) -> None:
    """Insert a measured label and transfer ownership to the destination page."""
    obj = pdfium.raw.FPDFPageObj_NewTextObj(document, b"Helvetica", label.size)
    if not obj:
        raise ValueError("Public label unavailable")

    transferred = False
    try:
        if not pdfium.raw.FPDFText_SetText(obj, utf16_buffer(label.text)):
            raise ValueError("Public label unavailable")
        left, bottom, right, top = (ctypes.c_float() for _ in range(4))
        if not pdfium.raw.FPDFPageObj_GetBounds(obj, left, bottom, right, top):
            raise ValueError("Public label measurement failed")
        if right.value - left.value > label.width + 0.1:
            raise ValueError("Public label does not fit")

        pdfium.raw.FPDFPageObj_Transform(obj, 1, 0, 0, 1, label.x, label.y)
        if not pdfium.raw.FPDFPageObj_SetFillColor(obj, 0, 0, 0, 255):
            raise ValueError("Public label color unavailable")
        # With a live page PDFium can take ownership before reporting failure.
        transferred = True
        if not pdfium.raw.FPDFPage_InsertObject(page, obj):
            raise ValueError("Public label insertion failed")
    finally:
        if not transferred:
            pdfium.raw.FPDFPageObj_Destroy(obj)


def _edit_pdf(
    source: bytes,
    labels: Mapping[int, Sequence[_Label]],
    remove_annotations: bool,
) -> tuple[bytes, bool]:
    removed = False
    with pdfium.PdfDocument(source) as document:
        document_handle = require_handle(document.raw)
        if pdfium.raw.FPDF_GetFormType(document_handle) != 0:
            raise ValueError("Interactive PDF forms require private review")
        attachments = document.count_attachments()
        if attachments > 64:
            raise ValueError("PDF attachment limit")
        for index in reversed(range(attachments)):
            document.del_attachment(index)
            removed = True
        for number in range(len(document)):
            with closing(document[number]) as page:
                page_handle = require_handle(page.raw)
                if pdfium.raw.FPDFPage_GetRawThumbnailData(
                    page_handle, None, 0
                ):
                    raise ValueError("PDF thumbnail sanitization unavailable")
                contains_image_or_form = False
                for obj in page.get_objects():
                    if pdfium.raw.FPDFPageObj_CountMarks(
                        require_handle(obj.raw)
                    ):
                        raise ValueError("Unsupported PDF marked content")
                    contains_image_or_form |= obj.type in (
                        pdfium.raw.FPDF_PAGEOBJ_IMAGE,
                        pdfium.raw.FPDF_PAGEOBJ_FORM,
                    )

                # Raster images and forms need a dedicated sanitizer before
                # this text-only contract admits their private metadata.
                if contains_image_or_form:
                    raise ValueError(
                        "Image and Form XObject sanitization unavailable"
                    )
                if remove_annotations:
                    count = pdfium.raw.FPDFPage_GetAnnotCount(page_handle)
                    if count < 0 or count > MAX_MATCHES:
                        raise ValueError("PDF annotation limit")
                    for index in reversed(range(count)):
                        if not pdfium.raw.FPDFPage_RemoveAnnot(
                            page_handle, index
                        ):
                            raise ValueError("PDF annotation removal failed")
                        removed = True
                for label in labels.get(number, ()):
                    _insert_label(document_handle, page_handle, label)
                page.gen_content()
        output = io.BytesIO()
        document.save(output, flags=pdfium.raw.FPDF_NO_INCREMENTAL)
        return output.getvalue(), removed


def _admit_pdf(source: bytes, rules: tuple[RedactionRule, ...]) -> int:
    """Bound the document shape and reject private text in unsupported outlines."""
    with pdfium.PdfDocument(source) as original:
        pages = len(original)
        if not 1 <= pages <= _MAX_PDF_PAGES:
            raise ValueError("PDF page limit")

        outline_chars = 0
        for index, bookmark in enumerate(original.get_toc()):
            title = bookmark.get_title()
            outline_chars += len(title)
            if index >= MAX_MATCHES or outline_chars > MAX_TEXT_CHARS:
                raise ValueError("PDF outline limit")
            if _find_spans(title, rules):
                raise ValueError("Private PDF outline requires review")
    return pages


@dataclass(frozen=True, slots=True)
class _RedactionPlan:
    """Record the original glyphs that must be removed or preserved."""

    survivors: Sequence[Counter[GlyphKey]]
    removed_glyphs: Sequence[set[GlyphKey]]
    labels: Mapping[int, Sequence[_Label]]
    masks: Sequence[Mask]
    secrets: set[tuple[str, bool]]
    match_count: int


def _plan_pdf(
    source: bytes, pages: int, rules: tuple[RedactionRule, ...]
) -> _RedactionPlan:
    """Map all admitted matches to PDF glyphs before modifying page content."""
    document = PdfDocument.from_bytes(source)
    _require_page_count(int(document.page_count), pages)
    if document.get_layers():
        raise ValueError("Unsupported PDF structure")
    survivors: list[Counter[GlyphKey]] = []
    removed_glyphs: list[set[GlyphKey]] = []
    labels: dict[int, list[_Label]] = {}
    masks: list[Mask] = []
    secrets: set[tuple[str, bool]] = set()
    count = 0
    characters = 0
    with pdfium.PdfDocument(source) as native:
        _require_page_count(len(native), pages)
        for page in range(pages):
            glyphs = _glyphs(native, page)
            text, mapping = _glyph_text(glyphs)
            characters += len(text)
            if not text.strip() or characters > MAX_TEXT_CHARS:
                raise ValueError("Readable text layer required")
            spans = _find_spans(text, rules)
            count += len(spans)
            if count > MAX_MATCHES:
                raise ValueError("PDF match limit")
            selected: set[_Glyph] = set()
            for span in spans:
                secret = text[span.start : span.end]
                if (
                    not secret.strip()
                    or secret.casefold() in span.replacement.casefold()
                ):
                    raise ValueError("Invalid public replacement")
                secrets.add((secret.casefold(), span.whole_name))
                matched = [
                    glyph
                    for glyph in mapping[span.start : span.end]
                    if glyph is not None
                ]
                selected.update(matched)
                lines: dict[float, list[_Glyph]] = {}
                for glyph in matched:
                    lines.setdefault(round(glyph.y, 1), []).append(glyph)
                for line in lines.values():
                    left = min(g.x for g in line)
                    bottom = min(g.y for g in line)
                    right = max(g.x + g.width for g in line)
                    top = max(g.y + g.height for g in line)
                    if span.replacement == "[REDACTED]":
                        height = top - bottom
                        inset = min(0.5, (right - left) * 0.1)
                        masks.append(
                            (
                                page,
                                (
                                    left + inset,
                                    bottom + height * 0.15,
                                    right - inset,
                                    bottom + height * 0.6,
                                ),
                            )
                        )
                if span.replacement != "[REDACTED]":
                    if len(lines) != 1 or not matched:
                        raise ValueError("Multiline label requires review")
                    first = matched[0]
                    labels.setdefault(page, []).append(
                        _Label(
                            first.x,
                            first.y,
                            max(g.x + g.width for g in matched) - first.x,
                            first.size,
                            span.replacement,
                        )
                    )
            removed_glyphs.append(
                {_key(glyph) for glyph in selected if glyph.char.strip()}
            )
            survivors.append(
                Counter(
                    _key(glyph)
                    for glyph in glyphs
                    if glyph not in selected and glyph.char.strip()
                )
            )
    return _RedactionPlan(
        survivors, removed_glyphs, labels, masks, secrets, count
    )


def _verify_pdf(output: bytes, pages: int, plan: _RedactionPlan) -> None:
    """Verify the emitted bytes independently after labels and metadata cleanup."""
    verifier = PdfDocument.from_bytes(output)
    _require_page_count(int(verifier.page_count), pages)
    if verifier.xmp_metadata():
        raise ValueError("PDF verification failed")
    verified_text: list[str] = []
    for page, actual in enumerate(_counters(output, pages)):
        if plan.survivors[page] - actual:
            raise ValueError("Unrelated PDF content changed")
        page_text = verifier.extract_text(page, extract_tables=False)
        for label in plan.labels.get(page, ()):
            if label.text not in page_text:
                raise ValueError("Public initials could not be preserved")
        verified_text.append(page_text)
    folded = "\n".join(verified_text).casefold() + "\n"
    if any(secret in folded for secret, bounded in plan.secrets if not bounded):
        raise ValueError("Private text remains")
    with pdfium.PdfDocument(output) as verification:
        aliases = tuple(secret for secret, bounded in plan.secrets if bounded)
        if aliases:
            # PDF Oxide can split a compound surname at its hyphen after glyph reconstruction.
            for page in range(pages):
                text, _ = _glyph_text(_glyphs(verification, page))
                text = text.casefold()
                for secret in aliases:
                    offset = text.find(secret)
                    while offset >= 0:
                        if _whole_name(text, offset, offset + len(secret)):
                            raise ValueError("Private name remains")
                        offset = text.find(secret, offset + len(secret))
        if (
            any(verification.get_metadata_dict().values())
            or verification.count_attachments()
            or pdfium.raw.FPDFDoc_GetJavaScriptActionCount(
                require_handle(verification.raw)
            )
        ):
            raise ValueError("Private PDF metadata remains")


@runtime_checkable
class _PdfSanitizer(Protocol):
    def __call__(
        self,
        *,
        scrub_metadata: bool,
        remove_javascript: bool,
        remove_embedded_files: bool,
    ) -> object: ...


class _PdfSanitizationReport(BaseModel):
    model_config = ConfigDict(
        strict=True, hide_input_in_errors=True, frozen=True
    )

    bytes_removed: int = Field(ge=0)


def _sanitize_pdf(document: PdfDocument) -> None:
    """Request all cleanup passes and validate the native report before saving."""
    sanitize: object = getattr(document, "sanitize_document", None)
    if not isinstance(sanitize, _PdfSanitizer):
        raise ValueError("PDF sanitization unavailable")

    report = sanitize(
        scrub_metadata=True, remove_javascript=True, remove_embedded_files=True
    )
    try:
        _PdfSanitizationReport.model_validate(report)
    except ValidationError:
        raise ValueError("Invalid PDF sanitization report") from None


def _redact_pdf(
    source: bytes, rules: tuple[RedactionRule, ...]
) -> tuple[bytes, int, int, bool]:
    pages = _admit_pdf(source, rules)
    source, annotations_removed = _edit_pdf(source, {}, True)
    plan = _plan_pdf(source, pages, rules)

    output = remove_pdf_glyphs(source, plan.removed_glyphs, plan.masks)
    for page, remaining in enumerate(_counters(output, pages)):
        if any(key in remaining for key in plan.removed_glyphs[page]):
            raise ValueError("Selected PDF glyphs remain")
        if plan.survivors[page] - remaining:
            raise ValueError("Unrelated PDF content changed")
    if plan.labels:
        output, _ = _edit_pdf(output, plan.labels, False)

    cleaned = PdfDocument.from_bytes(output)
    _sanitize_pdf(cleaned)
    output = cleaned.to_bytes(compress=False, garbage_collect=True)
    _verify_pdf(output, pages, plan)
    return output, plan.match_count, pages, annotations_removed


def project_document(request: RedactionInput) -> RedactionResult:
    """Project supported text and PDF input without releasing partial output.

    Args:
        request: Validated source content and deterministic redaction rules.

    Returns:
        A complete result with match counts and warnings for private review.

    Raises:
        ValueError: The input, rule, resource limit, or output verification
            does not satisfy the redaction contract.
    """
    source = base64.b64decode(
        request.content_base64.get_secret_value(), validate=True
    )
    if not source or len(source) > MAX_DOCUMENT_BYTES:
        raise ValueError("Document limit")
    warnings: list[Literal["annotations_removed", "no_matches"]] = []
    pages = 0
    if request.mime == "application/pdf":
        if not source.startswith(b"%PDF-"):
            raise ValueError("Invalid PDF")
        output, count, pages, removed = _redact_pdf(source, request.rules)
        if removed:
            warnings.append("annotations_removed")
    else:
        try:
            content = source.decode("utf-8")
        except UnicodeDecodeError:
            raise ValueError("Invalid UTF-8 document") from None
        projected, count = apply_rules(content, request.rules)
        output = projected.encode("utf-8")
    if len(output) > MAX_DOCUMENT_BYTES:
        raise ValueError("Output limit")
    if count == 0:
        warnings.append("no_matches")
    return RedactionResult(
        mime=request.mime,
        content_base64=base64.b64encode(output).decode("ascii"),
        match_count=count,
        pages=pages,
        warnings=tuple(warnings),
        layout_preserved=True,
    )
