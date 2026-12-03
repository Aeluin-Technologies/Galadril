"""Private source bytes stay in bounded native processing, outside model context."""

import asyncio
import base64
import ctypes
from collections.abc import AsyncIterator, Mapping, Sequence
from contextlib import closing

import httpx
import pypdfium2 as pdfium
import pytest
from fastapi import FastAPI
from galadril_scribe.redaction import RedactionFailure, RedactionRuntime
from galadril_scribe.redaction_contracts import (
    RedactionInput,
    RedactionResult,
    RedactionRule,
)
from galadril_scribe.redaction_engine import project_document
from galadril_scribe.redaction_names import initials
from galadril_scribe.redaction_pdf import (
    GlyphKey,
    character_text,
    remove_pdf_glyphs,
)
from pdf_oxide import DocumentBuilder, Pdf, PdfDocument


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def request(
    content: bytes, mime: str, rules: Sequence[Mapping[str, str | bool]]
) -> RedactionInput:
    return RedactionInput.model_validate(
        {
            "mime": mime,
            "content_base64": base64.b64encode(content).decode(),
            "rules": rules,
        }
    )


@pytest.mark.anyio
async def test_text_redaction_uses_literal_replacements_and_preserves_legal_dates() -> (
    None
):
    runtime = RedactionRuntime()
    source = "Jean-Daniel Durand écrit à alice@example.org, au 06 12 34 56 78. CE, 21 septembre 2015, n° 369808."
    result = await runtime.run(
        request(
            source.encode(),
            "text/plain",
            [
                {
                    "kind": "literal",
                    "pattern": "Jean-Daniel Durand",
                    "replacement": "J. D.",
                },
                {"kind": "email"},
                {"kind": "phone"},
            ],
        )
    )
    text = base64.b64decode(result.content_base64).decode()
    assert "Durand" not in text and "alice@example.org" not in text
    assert "06 12 34 56 78" not in text
    assert "J. D." in text and "21 septembre 2015, n° 369808" in text
    assert result.match_count == 3
    assert result.requires_review and result.coverage == "provided_rules_only"
    assert runtime.active == 0


@pytest.mark.anyio
async def test_custom_regex_is_non_backtracking_and_unsupported_syntax_is_refused(
    capsys: pytest.CaptureFixture[str],
) -> None:
    runtime = RedactionRuntime()
    for pattern in [r"(a)\1", r"(?<=PRIVATE)NAME", "("]:
        with pytest.raises(RedactionFailure):
            await runtime.run(
                request(
                    b"PRIVATE_NAME",
                    "text/plain",
                    [{"kind": "regex", "pattern": pattern}],
                )
            )
    result = await runtime.run(
        request(
            ("a" * 60000 + "!").encode(),
            "text/plain",
            [{"kind": "regex", "pattern": "^(a+)+$"}],
        )
    )
    assert result.match_count == 0
    assert "PRIVATE_NAME" not in capsys.readouterr().err


@pytest.mark.anyio
@pytest.mark.parametrize("isolated", [False, True])
async def test_pdf_redaction_preserves_layout_and_removes_original_metadata(
    isolated: bool,
) -> None:
    original = Pdf.from_text(
        "Monsieur Durand soutient que l'étudiant a répondu. alice@example.org"
    ).to_bytes()
    edited = PdfDocument.from_bytes(original)
    edited.set_author("PRIVATE_METADATA")
    edited.set_title("PRIVATE_TITLE")
    source = edited.to_bytes()
    original_document = PdfDocument.from_bytes(source)
    original_chars = original_document.extract_chars(0)
    position = "".join(char.char for char in original_chars).index("soutient")
    expected = tuple(
        tuple(char.bbox) for char in original_chars[position : position + 8]
    )
    payload = request(
        source,
        "application/pdf",
        [
            {
                "kind": "literal",
                "pattern": "Monsieur Durand",
                "replacement": "Monsieur D.",
            },
            {"kind": "email"},
        ],
    )
    result = (
        await RedactionRuntime().run(payload)
        if isolated
        else project_document(payload)
    )
    output = base64.b64decode(result.content_base64)
    document = PdfDocument.from_bytes(output)
    text = "\n".join(
        document.extract_text(i) for i in range(int(document.page_count))
    )
    assert "Durand" not in text and "alice@example.org" not in text
    assert "Monsieur D." in text
    with pdfium.PdfDocument(output) as native:
        page = native[0]
        textpage = page.get_textpage()
        try:
            assert "l'étudiant a répondu" in textpage.get_text_range()
        finally:
            textpage.close()
            page.close()
    assert b"PRIVATE_METADATA" not in output and b"PRIVATE_TITLE" not in output
    assert result.layout_preserved
    assert int(document.page_count) == int(original_document.page_count)
    retained_chars = document.extract_chars(0)
    retained = "".join(char.char for char in retained_chars).index("soutient")
    actual = tuple(
        tuple(char.bbox) for char in retained_chars[retained : retained + 8]
    )
    for before, after in zip(expected, actual, strict=True):
        assert after == pytest.approx(before, abs=0.1)
    assert source != output


@pytest.mark.anyio
async def test_malformed_pdf_returns_no_original_or_partial_document(
    capsys: pytest.CaptureFixture[str],
) -> None:
    runtime = RedactionRuntime()
    with pytest.raises(RedactionFailure):
        await runtime.run(
            request(
                b"%PDF-1.7 PRIVATE_SENTINEL invalid",
                "application/pdf",
                [{"kind": "email"}],
            )
        )
    assert runtime.active == 0
    assert "PRIVATE_SENTINEL" not in capsys.readouterr().err


def test_invalid_utf8_has_a_private_source_independent_error() -> None:
    payload = request(b"fixture byte \xff", "text/plain", [{"kind": "email"}])

    with pytest.raises(ValueError, match=r"^Invalid UTF-8 document$"):
        project_document(payload)


def test_invalid_regex_has_a_private_source_independent_error(
    capsys: pytest.CaptureFixture[str],
) -> None:
    marker = "ORDINARY_FIXTURE_RULE"
    payload = request(
        b"Ordinary source document",
        "text/plain",
        [{"kind": "regex", "pattern": "(" + marker}],
    )

    with pytest.raises(ValueError, match=r"^Invalid redaction pattern$"):
        project_document(payload)
    assert marker not in capsys.readouterr().err


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("Mme\t  Éléonore D’Orsay", "Mme É. D."),
        ("M.\tÉléonore Ève", "M. É. È."),
        ("Monsieur\u00a0Jean Évrard", "M. J. É."),
        ("Élodie Évrard", "É. É."),
    ],
)
def test_initials_preserve_only_titles_with_an_admitted_separator(
    name: str, expected: str
) -> None:
    assert initials(name) == expected


def test_pdf_page_budget_is_checked_before_editing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from galadril_scribe import redaction_engine

    document = DocumentBuilder()
    for _ in range(129):
        document.a4_page().done()
    source = document.build()

    def unexpected_edit(
        _source: bytes, _labels: object, _remove_annotations: bool
    ) -> tuple[bytes, bool]:
        pytest.fail("The native editor must not open out-of-budget pages")

    monkeypatch.setattr(redaction_engine, "_edit_pdf", unexpected_edit)
    with pytest.raises(ValueError, match=r"^PDF page limit$"):
        project_document(
            request(source, "application/pdf", [{"kind": "email"}])
        )


def test_pdf_page_counts_must_agree_before_extracting_glyphs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from galadril_scribe import redaction_engine

    class DifferingDocument:
        page_count = 2

        @classmethod
        def from_bytes(cls, _source: bytes) -> "DifferingDocument":
            return cls()

        def get_layers(self) -> list[str]:
            return []

    def unexpected_glyphs(
        _document: pdfium.PdfDocument, _page: int
    ) -> list[object]:
        pytest.fail("Disagreeing page counts must prevent glyph extraction")

    monkeypatch.setattr(redaction_engine, "PdfDocument", DifferingDocument)
    monkeypatch.setattr(redaction_engine, "_glyphs", unexpected_glyphs)
    with pytest.raises(ValueError, match=r"^PDF page count changed$"):
        project_document(
            request(
                Pdf.from_text("Ordinary source document").to_bytes(),
                "application/pdf",
                [{"kind": "email"}],
            )
        )


def test_pdf_verifies_public_labels_on_each_intended_page(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    document = DocumentBuilder()
    for line in ("Durand writes", "Durand reads"):
        document.a4_page().font("Helvetica", 12.0).at(72.0, 705.0).text(
            line
        ).done()
    source = document.build()
    payload = request(
        source,
        "application/pdf",
        [{"kind": "literal", "pattern": "Durand", "replacement": "D."}],
    )
    result = project_document(payload)
    assert result.match_count == 2
    transformed = PdfDocument.from_bytes(
        base64.b64decode(result.content_base64)
    )
    assert "D." in transformed.extract_text(0)
    assert "D." in transformed.extract_text(1)

    extract_text = PdfDocument.extract_text

    def incomplete_second_page(
        pdf: PdfDocument, page: int, *, extract_tables: bool
    ) -> str:
        text = extract_text(pdf, page, extract_tables=extract_tables)
        return text.replace("D.", "") if page == 1 else text

    monkeypatch.setattr(PdfDocument, "extract_text", incomplete_second_page)
    with pytest.raises(
        ValueError, match="Public initials could not be preserved"
    ):
        project_document(payload)


def test_pdf_verification_refuses_metadata_left_by_sanitizer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = Pdf.from_text("Durand reads.").to_bytes()

    def retain_metadata(
        document: PdfDocument, **_options: bool
    ) -> dict[str, int]:
        """Return synthetic metadata to the final verifier."""
        document.set_author("Synthetic author")
        return {"bytes_removed": 0}

    monkeypatch.setattr(PdfDocument, "sanitize_document", retain_metadata)
    with pytest.raises(ValueError, match="Private PDF metadata remains"):
        project_document(
            request(
                source,
                "application/pdf",
                [{"kind": "literal", "pattern": "Durand"}],
            )
        )


def test_pdf_verification_refuses_an_invalid_sanitization_report(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def invalid_report(_document: PdfDocument, **_options: bool) -> object:
        return {"bytes_removed": False}

    monkeypatch.setattr(PdfDocument, "sanitize_document", invalid_report)
    with pytest.raises(ValueError, match="Invalid PDF sanitization report"):
        project_document(
            request(
                Pdf.from_text("Durand reads.").to_bytes(),
                "application/pdf",
                [{"kind": "literal", "pattern": "Durand"}],
            )
        )


def test_pdfium_descendants_close_with_their_document(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = Pdf.from_text("Ordinary source document").to_bytes()
    with pdfium.PdfDocument(source) as document:
        page = document[0]
        text = page.get_textpage()
        assert document.raw and page.raw and text.raw
        assert character_text(text, 0) == "O"

    assert document.raw is None and page.raw is None and text.raw is None

    def unexpected_native_read(
        _page: pdfium.raw.FPDF_TEXTPAGE, _index: int
    ) -> int:
        pytest.fail("A closed text handle must not reach PDFium")

    monkeypatch.setattr(
        pdfium.raw, "FPDFText_GetUnicode", unexpected_native_read
    )
    with pytest.raises(ValueError, match=r"^PDF native handle is unavailable$"):
        character_text(text, 0)


def test_rules_reject_code_callbacks_and_empty_patterns() -> None:
    for value in [
        {"kind": "python", "pattern": "print('unsafe')"},
        {"kind": "regex", "pattern": ""},
        {"kind": "email", "pattern": ".*"},
    ]:
        with pytest.raises(ValueError):
            RedactionRule.model_validate(value)


@pytest.mark.anyio
async def test_native_api_does_not_invoke_models_or_echo_private_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from galadril_scribe import redaction_api

    app = FastAPI()
    redaction_api.install_redaction(app, RedactionRuntime())
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://scribe"
    ) as client:
        response = await client.post(
            "/documents/redact",
            json={
                "mime": "text/plain",
                "content_base64": base64.b64encode(
                    b"alice@example.org"
                ).decode(),
                "rules": [{"kind": "email"}],
            },
        )
        assert response.status_code == 200
        result = RedactionResult.model_validate_json(response.content)
        assert base64.b64decode(result.content_base64) == b"[REDACTED]"
        assert result.requires_review
        rejected = await client.post(
            "/documents/redact",
            json={
                "mime": "application/pdf",
                "content_base64": base64.b64encode(
                    b"PRIVATE_INVALID_PDF"
                ).decode(),
                "rules": [{"kind": "email"}],
            },
        )
        assert rejected.status_code == 422
        assert "PRIVATE_INVALID_PDF" not in rejected.text
        invalid = await client.post(
            "/documents/redact", json={"mime": "PRIVATE_INVALID_KIND"}
        )
        assert invalid.status_code == 422
        assert "PRIVATE_INVALID_KIND" not in invalid.text
        monkeypatch.setattr(redaction_api, "MAX_WIRE_BYTES", 32)
        assert (
            await client.post("/documents/redact", content=b"x" * 33)
        ).status_code == 413


@pytest.mark.anyio
async def test_redaction_capacity_and_cancellation_release_worker_slots() -> (
    None
):
    runtime = RedactionRuntime()
    runtime.active = 2
    payload = request(b"alice@example.org", "text/plain", [{"kind": "email"}])
    with pytest.raises(RedactionFailure):
        await runtime.run(payload)
    assert runtime.active == 2
    runtime.active = 0
    task = asyncio.create_task(runtime.run(payload))
    await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert runtime.active == 0


@pytest.mark.parametrize(
    "rules",
    [
        [{"kind": "regex", "pattern": "^"}],
        [
            {"kind": "literal", "pattern": "alice"},
            {"kind": "literal", "pattern": "alice@example.org"},
        ],
    ],
)
def test_zero_width_and_conflicting_rules_are_refused(
    rules: list[dict[str, str]],
) -> None:
    with pytest.raises(ValueError):
        project_document(request(b"alice@example.org", "text/plain", rules))


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("Jean-Daniel Durand", "J. D."),
        ("Monsieur Durand", "Monsieur D."),
        ("Mme Marie Dupont", "Mme M. D."),
    ],
)
def test_initials_are_generated_locally_without_regex_code(
    source: str, expected: str
) -> None:
    result = project_document(
        request(
            source.encode(),
            "text/plain",
            [
                {
                    "kind": "literal",
                    "pattern": source,
                    "replacement_mode": "initials",
                }
            ],
        )
    )
    assert base64.b64decode(result.content_base64).decode() == expected


@pytest.mark.parametrize("mime", ["text/plain", "application/pdf"])
def test_full_name_rule_also_replaces_an_initial_followed_by_the_surname(
    mime: str,
) -> None:
    source = (
        "R. Lenoir intervient. P. Lenoir répond. R. Lenoir-Dupont confirme."
    )
    original = (
        source.encode()
        if mime == "text/plain"
        else Pdf.from_text(source).to_bytes()
    )
    result = project_document(
        request(
            original,
            mime,
            [
                {
                    "kind": "literal",
                    "pattern": "Rémi Lenoir",
                    "replacement_mode": "initials",
                }
            ],
        )
    )
    output = base64.b64decode(result.content_base64)
    if mime == "application/pdf":
        with pdfium.PdfDocument(output) as document:
            text = document[0].get_textpage().get_text_range()
    else:
        text = output.decode()
    assert result.match_count == 1
    assert "R. Lenoir intervient" not in text
    assert "R. Lenoir-Dupont" in text
    assert "R. L." in text
    assert "P. Lenoir" in text


def test_bounded_unicode_name_patterns_support_compound_names() -> None:
    pattern = r"\b(?:Monsieur|Madame|Jean|Marie|Pierre|René|Jacques|François|Michel|André)[ \t]+[\p{L}][\p{L}\p{M}'’\-]{1,40}(?:[ \t]+[A-ZÀ-ÖØ-Ý][\p{L}\p{M}'’\-]{1,40})?\b"
    result = project_document(
        request(
            b"Monsieur Durand",
            "text/plain",
            [
                {
                    "kind": "regex",
                    "pattern": pattern,
                    "replacement_mode": "initials",
                    "case_sensitive": True,
                }
            ],
        )
    )
    assert base64.b64decode(result.content_base64).decode() == "Monsieur D."


def pdf_fixture(
    content: bytes, custom_widths: bool = False, private_outline: bool = False
) -> bytes:
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        (
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /FirstChar 32 /LastChar 126 /Widths ["
            + b"600 " * 95
            + b"] >>"
            if custom_widths
            else b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"
        ),
        b"<< /Length "
        + str(len(content)).encode()
        + b" >>\nstream\n"
        + content
        + b"\nendstream",
    ]
    if private_outline:
        objects[0] = b"<< /Type /Catalog /Pages 2 0 R /Outlines 6 0 R >>"
        objects.extend(
            [
                b"<< /Type /Outlines /First 7 0 R /Last 7 0 R /Count 1 >>",
                b"<< /Title (Durand) /Parent 6 0 R /Dest [3 0 R /Fit] >>",
            ]
        )
    body = bytearray(b"%PDF-1.7\n")
    offsets = [0]
    for index, obj in enumerate(objects, 1):
        offsets.append(len(body))
        body.extend(str(index).encode() + b" 0 obj\n" + obj + b"\nendobj\n")
    xref = len(body)
    body.extend(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode())
    for offset in offsets[1:]:
        body.extend(f"{offset:010d} 00000 n \n".encode())
    body.extend(
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    )
    return bytes(body)


def test_pdf_redaction_refuses_private_matches_in_outlines() -> None:
    source = pdf_fixture(
        b"BT /F1 12 Tf 72 705 Td (Durand public text) Tj ET",
        private_outline=True,
    )
    with pytest.raises(ValueError, match="Private PDF outline requires review"):
        project_document(
            request(
                source,
                "application/pdf",
                [{"kind": "literal", "pattern": "Durand"}],
            )
        )


def test_pdf_redaction_refuses_unhandled_marked_content() -> None:
    source = pdf_fixture(
        b"/Span << /ActualText (PRIVATE_SENTINEL) >> BDC "
        b"BT /F1 12 Tf 72 705 Td (Durand public text) Tj ET EMC"
    )
    with pytest.raises(ValueError, match="Unsupported PDF marked content"):
        project_document(
            request(
                source,
                "application/pdf",
                [{"kind": "literal", "pattern": "Durand"}],
            )
        )


def test_pdf_redaction_refuses_unhandled_page_thumbnails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = pdf_fixture(b"BT /F1 12 Tf 72 705 Td (Durand public text) Tj ET")

    def thumbnail_size(_page: object, _buffer: object, _length: int) -> int:
        return 32

    monkeypatch.setattr(
        pdfium.raw, "FPDFPage_GetRawThumbnailData", thumbnail_size
    )
    with pytest.raises(
        ValueError, match="PDF thumbnail sanitization unavailable"
    ):
        project_document(
            request(
                source,
                "application/pdf",
                [{"kind": "literal", "pattern": "Durand"}],
            )
        )


def test_pdf_redaction_keeps_text_on_a_tightly_spaced_adjacent_line() -> None:
    result = project_document(
        request(
            pdf_fixture(
                b"BT /F1 12 Tf 72 705 Td (Reference text must remain intact.) Tj 0 -12 Td (Monsieur Durand soutient sa demande.) Tj ET"
            ),
            "application/pdf",
            [
                {
                    "kind": "literal",
                    "pattern": "Monsieur Durand",
                    "replacement_mode": "initials",
                }
            ],
        )
    )
    document = PdfDocument.from_bytes(base64.b64decode(result.content_base64))
    text = document.extract_text(0)
    assert "Reference text must remain intact." in text
    assert "Monsieur D." in text and "Durand" not in text


def test_pdf_redaction_keeps_custom_font_advances() -> None:
    source = pdf_fixture(
        b"BT /F1 12 Tf 72 705 Td (Monsieur Durand soutient sa demande.) Tj ET",
        custom_widths=True,
    )
    result = project_document(
        request(
            source,
            "application/pdf",
            [
                {
                    "kind": "literal",
                    "pattern": "Monsieur Durand",
                    "replacement_mode": "initials",
                }
            ],
        )
    )
    document = PdfDocument.from_bytes(base64.b64decode(result.content_base64))
    assert "soutient sa demande" in document.extract_text(0)


@pytest.mark.parametrize(
    "state", [b"1.25 Tc", b"83 Tz", b"0.8 0 0 1 72 705 Tm"]
)
def test_pdf_redaction_preserves_text_state_advances(state: bytes) -> None:
    source = pdf_fixture(
        b"BT /F1 12 Tf 72 705 Td "
        + state
        + b" [(Monsieur Du) -20 (rand) -40 ( soutient sa demande.)] TJ ET"
    )
    result = project_document(
        request(
            source,
            "application/pdf",
            [
                {
                    "kind": "literal",
                    "pattern": "Monsieur Durand",
                    "replacement_mode": "initials",
                }
            ],
        )
    )
    assert result.match_count == 1
    document = PdfDocument.from_bytes(base64.b64decode(result.content_base64))
    assert "Durand" not in document.extract_text(0)


@pytest.mark.anyio
async def test_native_api_limits_inflight_bodies_before_parsing_private_data() -> (
    None
):
    from galadril_scribe.redaction_api import install_redaction

    app = FastAPI()
    install_redaction(app, RedactionRuntime())
    entered = asyncio.Semaphore(0)
    release = asyncio.Event()

    async def body() -> AsyncIterator[bytes]:
        entered.release()
        await release.wait()
        yield b"{}"

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://scribe"
    ) as client:
        pending = [
            asyncio.create_task(
                client.post("/documents/redact", content=body())
            )
            for _ in range(2)
        ]
        try:
            for _ in pending:
                await asyncio.wait_for(entered.acquire(), timeout=1)
            response = await client.post(
                "/documents/redact",
                json={
                    "mime": "text/plain",
                    "content_base64": "eA==",
                    "rules": [{"kind": "email"}],
                },
            )
            assert response.status_code == 429
        finally:
            release.set()
            await asyncio.gather(*pending)


def glyph_positions(source: bytes) -> list[GlyphKey]:
    """Observe character origins through PDFium without redaction internals."""
    positions: list[GlyphKey] = []
    with (
        pdfium.PdfDocument(source) as document,
        closing(document[0]) as page,
        closing(page.get_textpage()) as text,
    ):
        handle = text.raw
        assert handle
        for index in range(text.count_chars()):
            char = character_text(text, index)
            if char.isspace():
                continue
            x, y = ctypes.c_double(), ctypes.c_double()
            assert pdfium.raw.FPDFText_GetCharOrigin(handle, index, x, y)
            positions.append((char, round(x.value * 10), round(y.value * 10)))
    return positions


def test_character_surgery_keeps_unselected_glyph_origins_and_removes_originals() -> (
    None
):
    from collections import Counter

    source = pdf_fixture(
        b"BT /F1 12 Tf 72 705 Td 1.25 Tc 83 Tz [(Monsieur Du) -20 (rand) -40 ( soutient sa demande.)] TJ ET"
    )
    glyphs = glyph_positions(source)
    text = "".join(char for char, _, _ in glyphs)
    start = text.index("Durand")
    selected = set(glyphs[start : start + 6])
    output = remove_pdf_glyphs(source, [selected], [])
    remaining = glyph_positions(output)
    assert selected.isdisjoint(remaining)
    assert Counter(remaining) == Counter(
        glyph for glyph in glyphs if glyph not in selected
    )


def test_pdfium_discretionary_hyphens_are_not_treated_as_unknown_characters() -> (
    None
):
    source = pdf_fixture(
        b"BT /F1 12 Tf 72 705 Td (Monsieur Durand cite une proce-) Tj 0 -14 Td (dure distincte.) Tj ET"
    )
    result = project_document(
        request(
            source,
            "application/pdf",
            [
                {
                    "kind": "literal",
                    "pattern": "Monsieur Durand",
                    "replacement_mode": "initials",
                }
            ],
        )
    )
    assert result.match_count == 1
    assert "Durand" not in PdfDocument.from_bytes(
        base64.b64decode(result.content_base64)
    ).extract_text(0)


@pytest.mark.parametrize("discretionary", [False, True])
def test_subset_font_hyphens_survive_missing_reverse_unicode_mapping(
    monkeypatch: pytest.MonkeyPatch,
    discretionary: bool,
) -> None:
    original = pdfium.raw.FPDFText_SetText

    def missing_hyphen_mapping(
        obj: pdfium.raw.FPDF_PAGEOBJECT, text: ctypes.Array[ctypes.c_ushort]
    ) -> int:
        if bytes(text).startswith(b"-\0"):
            return 1
        return original(obj, text)

    monkeypatch.setattr(pdfium.raw, "FPDFText_SetText", missing_hyphen_mapping)
    content = (
        b"BT /F1 12 Tf 72 705 Td (Monsieur Durand cite une proce-) Tj 0 -14 Td (dure distincte.) Tj ET"
        if discretionary
        else b"BT /F1 12 Tf 72 705 Td (Monsieur Durand cite une sous-section.) Tj ET"
    )
    source = pdf_fixture(content)
    result = project_document(
        request(
            source,
            "application/pdf",
            [
                {
                    "kind": "literal",
                    "pattern": "Monsieur Durand",
                    "replacement_mode": "initials",
                }
            ],
        )
    )
    assert result.match_count == 1


def test_pdfium_failed_insert_does_not_destroy_an_already_transferred_object(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = pdf_fixture(
        b"BT /F1 12 Tf 72 705 Td (Durand keeps this text.) Tj ET"
    )
    selected = set(glyph_positions(source)[:6])
    destroyed: list[pdfium.raw.FPDF_PAGEOBJECT] = []
    original_destroy = pdfium.raw.FPDFPageObj_Destroy

    def transferred_failure(
        _page: pdfium.raw.FPDF_PAGE, obj: pdfium.raw.FPDF_PAGEOBJECT
    ) -> int:
        original_destroy(obj)
        return 0

    def track_double_destroy(obj: pdfium.raw.FPDF_PAGEOBJECT) -> None:
        destroyed.append(obj)

    monkeypatch.setattr(
        pdfium.raw, "FPDFPage_InsertObject", transferred_failure
    )
    monkeypatch.setattr(pdfium.raw, "FPDFPageObj_Destroy", track_double_destroy)
    with pytest.raises(ValueError):
        remove_pdf_glyphs(source, [selected], [])
    assert not destroyed


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__]))
