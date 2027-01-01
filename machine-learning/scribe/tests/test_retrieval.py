"""Document ranking preserves evidence IDs and only traverses the supplied scope."""

import base64
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Literal

import pytest
from eru.documents import Entity, ExtractionPolicy, Projection
from galadril_scribe.retrieval import (
    Fact,
    Passage,
    fuse_ranks,
    structural_chunks,
)
from galadril_scribe.retrieval_contracts import (
    EmbeddedTexts,
    EmbedTexts,
    FactCandidate,
    ParseDocument,
    RankPassages,
    Recognition,
    RecognizedFacts,
    RecognizeFacts,
)
from galadril_scribe.retrieval_runtime import DocumentRuntime
from pydantic_ai.models.test import TestModel
from pydantic_ai.profiles import ModelProfile


class _KnowledgeFixture:
    """Fail if a test invokes a knowledge operation it did not provide."""

    async def entities(
        self, text: str, policy: ExtractionPolicy | None = None
    ) -> tuple[Entity, ...]:
        raise AssertionError("Entity proposals were not requested")

    async def extract(
        self, text: str, policy: ExtractionPolicy | None = None
    ) -> Projection:
        raise AssertionError("Extraction was not requested")

    async def recognize(self, request: RecognizeFacts) -> RecognizedFacts:
        raise AssertionError("Recognition was not requested")


@pytest.mark.anyio
async def test_background_document_work_cannot_block_interactive_admission() -> (
    None
):
    import asyncio

    import httpx
    from fastapi import FastAPI
    from galadril_scribe.retrieval_api import install_documents
    from galadril_scribe.retrieval_contracts import ParsedDocument

    entered = asyncio.Semaphore(0)
    release = asyncio.Event()

    class Runtime(DocumentRuntime):
        async def parse(self, request: ParseDocument) -> ParsedDocument:
            entered.release()
            await release.wait()
            return ParsedDocument(units=(), warnings=())

        async def embed(self, request: EmbedTexts) -> EmbeddedTexts:
            return EmbeddedTexts(profile_id="a" * 64, vectors=((1.0,),))

    app = FastAPI()
    install_documents(app, Runtime())
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://scribe"
    ) as client:
        body = {
            "mime": "text/plain",
            "content": base64.b64encode(b"evidence").decode(),
            "checksum": hashlib.sha256(b"evidence").hexdigest(),
        }
        pending = [
            asyncio.create_task(client.post("/documents/parse", json=body))
            for _ in range(2)
        ]
        try:
            for _ in pending:
                await asyncio.wait_for(entered.acquire(), timeout=1)
            assert (
                await client.post("/documents/parse", json=body)
            ).status_code == 429
            assert (
                await client.post(
                    "/documents/embed", json={"texts": ["query"], "query": True}
                )
            ).status_code == 200
        finally:
            release.set()
            await asyncio.gather(*pending)


@pytest.mark.anyio
async def test_protected_document_rpc_expires_without_publishing_a_result() -> (
    None
):
    import asyncio
    import time

    import httpx
    from fastapi import FastAPI
    from galadril_scribe.retrieval_api import install_documents

    calls: list[str] = []
    joined = asyncio.Event()

    class Runtime(DocumentRuntime):
        async def embed(self, request: EmbedTexts) -> EmbeddedTexts:
            (text,) = request.texts
            calls.append(text)
            if text == "stalled":
                try:
                    await asyncio.sleep(10)
                finally:
                    joined.set()
            return EmbeddedTexts(profile_id="a" * 64, vectors=((1.0,),))

    app = FastAPI()
    install_documents(app, Runtime())
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://scribe"
    ) as client:
        for header, status in (
            ("invalid", 422),
            (str(time.time_ns() // 1_000_000 - 1), 408),
        ):
            response = await client.post(
                "/documents/embed",
                json={"texts": ["forbidden"]},
                headers={"x-galadril-effect-deadline": header},
            )
            assert response.status_code == status
        assert calls == []

        response = await client.post(
            "/documents/embed",
            json={"texts": ["stalled"]},
            headers={
                "x-galadril-effect-deadline": str(
                    time.time_ns() // 1_000_000 + 100
                )
            },
        )
        assert response.status_code == 408
        assert joined.is_set()

        response = await client.post(
            "/documents/embed", json={"texts": ["other"]}
        )
        assert response.status_code == 200
        assert calls == ["stalled", "other"]


def test_recognition_anchors_distinctive_names_without_matching_substrings() -> (
    None
):
    from galadril_scribe.retrieval_contracts import RecognizeFacts
    from galadril_scribe.retrieval_eru import anchored_indices

    request = RecognizeFacts(
        query="Where does Alice work?",
        facts=(
            FactCandidate(
                passage_id="a" * 64,
                ordinal=0,
                fact=Fact(
                    subject="Alice", predicate="works at", object="Laboratory"
                ),
                similarity=0.8,
            ),
            FactCandidate(
                passage_id="b" * 64,
                ordinal=0,
                fact=Fact(
                    subject="Malice", predicate="works at", object="Laboratory"
                ),
                similarity=0.8,
            ),
        ),
    )
    assert anchored_indices(request) == (0,)


@pytest.mark.anyio
async def test_local_extraction_precedes_chat_and_rejected_relations_are_visible() -> (
    None
):
    from eru.documents import ExtractionPolicy, Projection
    from eru.documents import Fact as EruFact
    from galadril_scribe.retrieval_contracts import ExtractFacts, ExtractPassage

    class Knowledge(_KnowledgeFixture):
        async def extract(
            self, text: str, policy: ExtractionPolicy | None = None
        ) -> Projection:
            return Projection(
                facts=(
                    EruFact(
                        subject="Alice", predicate="works in", object="Lorraine"
                    ),
                ),
                candidates=2,
                rejected=1,
            )

        async def recognize(self, request: RecognizeFacts) -> RecognizedFacts:
            raise AssertionError("Recognition was not requested")

    runtime = DocumentRuntime(knowledge=Knowledge())
    result = await runtime.extract(
        ExtractFacts(
            passages=(
                ExtractPassage(id="a" * 64, text="Alice works in Lorraine"),
            )
        )
    )
    assert result.passages[0].facts[0].subject == "Alice"
    assert "graph_relations_rejected" in result.warnings


@pytest.mark.anyio
async def test_local_extraction_failure_returns_partial_evidence_without_failing_conversation() -> (
    None
):
    from galadril_scribe.retrieval_contracts import ExtractFacts, ExtractPassage

    class Knowledge(_KnowledgeFixture):
        async def extract(
            self, text: str, policy: ExtractionPolicy | None = None
        ) -> Projection:
            raise RuntimeError("private-document")

        async def recognize(self, request: RecognizeFacts) -> RecognizedFacts:
            raise RuntimeError("private-document")

    result = await DocumentRuntime(knowledge=Knowledge()).extract(
        ExtractFacts(
            passages=(
                ExtractPassage(id="a" * 64, text="Alice works in Lorraine"),
            )
        )
    )
    assert result.passages[0].facts == ()
    assert result.warnings == ("graph_extraction_unavailable",)


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.mark.anyio
async def test_remote_relations_skip_local_reasoner_and_enforce_native_schema() -> (
    None
):
    from eru.documents import Entity
    from galadril_scribe.retrieval_contracts import ExtractFacts, ExtractPassage
    from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart
    from pydantic_ai.models.function import AgentInfo, FunctionModel

    calls: list[str] = []

    class Knowledge:
        async def entities(
            self, text: str, policy: ExtractionPolicy | None = None
        ) -> tuple[Entity, ...]:
            calls.append("entities")
            return (Entity(id="ent_0", text="Alice", type="PERSON"),)

        async def extract(
            self, text: str, policy: ExtractionPolicy | None = None
        ) -> Projection:
            raise AssertionError(
                "Remote mode must not run local relations first"
            )

        async def recognize(self, request: RecognizeFacts) -> RecognizedFacts:
            raise AssertionError("Recognition was not requested")

    def remote(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        calls.append("remote")
        assert info.model_request_parameters.output_mode == "native"
        assert info.model_request_parameters.output_object is not None
        assert info.model_request_parameters.output_object.strict is True
        assert "Alice" in str(messages)
        return ModelResponse(
            parts=[
                TextPart(
                    content='{"facts":[{"subject":"Alice","subject_type":"PERSON","predicate":"visits","object":"Paris","object_type":"LOCATION","evidence":"Alice visits Paris"}]}'
                )
            ]
        )

    runtime = DocumentRuntime(
        knowledge=Knowledge(), relation_model=FunctionModel(remote)
    )
    result = await runtime.extract(
        ExtractFacts(
            passages=(ExtractPassage(id="a" * 64, text="Alice visits Paris"),)
        )
    )
    assert calls == ["entities", "remote"]
    assert result.passages[0].facts[0].object == "Paris"


def test_remote_relation_extraction_is_enabled_by_default_and_can_be_disabled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from galadril_scribe.contracts import Settings

    settings = Settings(gateway_tools_url="http://gateway/internal/chat/tools")
    assert settings.document_remote_relations
    assert settings.document_relation_model == "gpt-5.6-terra"
    monkeypatch.setenv("SCRIBE_DOCUMENT_REMOTE_RELATIONS", "false")
    assert not Settings(
        gateway_tools_url="http://gateway/internal/chat/tools"
    ).document_remote_relations


@pytest.mark.anyio
@pytest.mark.parametrize("fails_while_draining", [False, True])
async def test_cancelled_native_extraction_retains_admission_until_worker_stops(
    monkeypatch: pytest.MonkeyPatch, fails_while_draining: bool
) -> None:
    import asyncio
    import threading

    from galadril_scribe.retrieval_eru import LocalEru

    loop = asyncio.get_running_loop()
    started = asyncio.Event()
    release = threading.Event()
    calls: list[str] = []

    def blocking(
        self: LocalEru, text: str, policy: ExtractionPolicy | None
    ) -> Projection:
        calls.append(text)
        loop.call_soon_threadsafe(started.set)
        if not release.wait(timeout=5):
            raise RuntimeError("Native test worker was not released")
        if fails_while_draining and text == "first":
            raise RuntimeError(
                "Synthetic native extraction failure after cancellation"
            )
        return Projection(facts=(), candidates=0, rejected=0)

    monkeypatch.setattr(LocalEru, "_extract", blocking)
    knowledge = LocalEru("/unused")
    first = asyncio.create_task(knowledge.extract("first"))
    second: asyncio.Task[Projection] | None = None
    try:
        await asyncio.wait_for(started.wait(), timeout=2)
        first.cancel()
        await asyncio.sleep(0)
        first.cancel()
        await asyncio.sleep(0)
        assert not first.done()
        second = asyncio.create_task(knowledge.extract("second"))
        await asyncio.sleep(0.02)
        assert calls == ["first"]
    finally:
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await first
        if second is not None:
            await second


@pytest.mark.anyio
async def test_remote_relations_still_reject_invented_evidence() -> None:
    from galadril_scribe.retrieval_contracts import ExtractFacts, ExtractPassage

    runtime = DocumentRuntime(
        relation_model=TestModel(
            custom_output_text=json.dumps(
                {
                    "facts": [
                        {
                            "subject": "Invented",
                            "subject_type": "PERSON",
                            "object_type": "LOCATION",
                            "predicate": "owns",
                            "object": "Lorraine",
                            "evidence": "Alice works in Lorraine",
                        }
                    ]
                }
            ),
            profile=ModelProfile(supports_json_schema_output=True),
        )
    )
    result = await runtime.extract(
        ExtractFacts(
            passages=(
                ExtractPassage(id="a" * 64, text="Alice works in Lorraine"),
            )
        )
    )
    assert not result.passages[0].facts
    assert "graph_relations_rejected" in result.warnings


@pytest.mark.anyio
async def test_document_parsing_preserves_provenance_and_verifies_the_source_checksum() -> (
    None
):
    content = "La charte prévoit une procédure en cas d’irrégularité.".encode()
    runtime = DocumentRuntime()
    parsed = await runtime.parse(
        ParseDocument(
            mime="text/plain",
            content=base64.b64encode(content).decode(),
            checksum=hashlib.sha256(content).hexdigest(),
        )
    )
    assert parsed.units[0].text == content.decode()
    assert parsed.units[0].start == 0
    with pytest.raises(ValueError):
        await runtime.parse(
            ParseDocument(
                mime="text/plain",
                content=base64.b64encode(content).decode(),
                checksum="a" * 64,
            )
        )


@pytest.mark.anyio
async def test_hipporag_recognition_and_local_reranking_keep_source_identifiers() -> (
    None
):
    class Reranker:
        profile_id = "local-reranker"

        async def scores(
            self, query: str, documents: tuple[str, ...]
        ) -> tuple[float, ...]:
            return tuple(0.8 for _ in documents)

    calls: list[str] = []

    class Embedder:
        async def embed(self, request: EmbedTexts) -> EmbeddedTexts:
            if not request.query:
                calls.extend(request.texts)

            return EmbeddedTexts(
                profile_id="a" * 64,
                vectors=tuple(
                    tuple(
                        (byte + 1) / 256
                        for byte in hashlib.sha256(text.encode()).digest()[:4]
                    )
                    for text in request.texts
                ),
            )

    first, second = "a" * 64, "b" * 64
    passages = (
        Passage(
            id=first,
            text="Alice directs the laboratory.",
            dense_score=0.9,
            facts=(
                Fact(subject="Alice", predicate="directs", object="Laboratory"),
            ),
        ),
        Passage(
            id=second,
            text="The laboratory belongs to Lorraine.",
            dense_score=0.1,
            facts=(
                Fact(
                    subject="Laboratory",
                    predicate="belongs to",
                    object="Lorraine",
                ),
            ),
        ),
    )
    runtime = DocumentRuntime(
        embedder=Embedder(),
        private_memory=True,
        reranker=Reranker(),
        recognition_model=TestModel(custom_output_args={"indices": [0]}),
    )
    await runtime.embed(
        EmbedTexts(texts=tuple(passage.text for passage in passages))
    )
    result = await runtime.rank(
        RankPassages(
            query="Where is Alice’s laboratory?",
            passages=passages,
            strategy="hipporag2",
            facts=(
                FactCandidate(
                    passage_id=first,
                    ordinal=0,
                    fact=passages[0].facts[0],
                    similarity=0.9,
                ),
            ),
        )
    )
    assert {item.id for item in result.passages} == {first, second}
    assert all(item.graph_score is not None for item in result.passages)
    assert result.reranker_profile == "local-reranker"
    assert result.engine == "hipporag2-official"
    assert all(calls.count(passage.text) == 1 for passage in passages)
    await runtime.close()


@pytest.mark.anyio
async def test_empty_official_recognition_reports_dense_fallback_without_fake_graph_scores() -> (
    None
):
    from galadril_scribe.retrieval_contracts import Recognition

    class Embedder:
        async def embed(self, request: EmbedTexts) -> EmbeddedTexts:
            return EmbeddedTexts(
                profile_id="a" * 64,
                vectors=tuple((1.0, 0.0) for _ in request.texts),
            )

    runtime = DocumentRuntime(embedder=Embedder(), private_memory=True)
    try:
        result = await runtime.rank(
            RankPassages(
                query="Unrelated question",
                strategy="hipporag2",
                recognized=Recognition(),
                passages=(
                    Passage(
                        id="evidence",
                        text="Alice directs Lab",
                        facts=(
                            Fact(
                                subject="Alice",
                                predicate="directs",
                                object="Lab",
                            ),
                        ),
                    ),
                ),
            )
        )
        assert result.engine == "hipporag2-official"
        assert "graph_dense_fallback" in result.warnings
        assert result.passages and all(
            item.graph_score is None for item in result.passages
        )
    finally:
        await runtime.close()


@pytest.mark.anyio
async def test_reranker_failure_degrades_without_losing_the_conversation() -> (
    None
):
    class Reranker:
        profile_id = "unavailable"

        async def scores(
            self, query: str, documents: tuple[str, ...]
        ) -> tuple[float, ...]:
            raise RuntimeError("private backend diagnostics")

    runtime = DocumentRuntime(reranker=Reranker())
    selected = RankPassages(
        query="Proof",
        passages=(Passage(id="proof", text="Evidence", dense_score=0.9),),
    )
    result = await runtime.rank(selected)
    assert result.passages[0].id == "proof"
    assert "reranker_unavailable" in result.warnings


@pytest.mark.anyio
async def test_final_reranker_does_not_add_incommensurate_pagerank_scores(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from galadril_scribe.retrieval_contracts import Recognition

    async def graph(
        self: DocumentRuntime, request: RankPassages, selected: Recognition
    ) -> tuple[dict[str, float], bool]:
        return {"relevant": 0.001, "decoy": 0.99}, True

    class Reranker:
        profile_id = "local"

        async def scores(
            self, query: str, documents: tuple[str, ...]
        ) -> tuple[float, ...]:
            return tuple(
                0.8 if text == "Relevant legal ground" else 0.7
                for text in documents
            )

    monkeypatch.setattr(DocumentRuntime, "_official_rank", graph)
    result = await DocumentRuntime(reranker=Reranker()).rank(
        RankPassages(
            query="Legal grounds?",
            strategy="hipporag2",
            recognized=Recognition(),
            passages=(
                Passage(id="relevant", text="Relevant legal ground"),
                Passage(id="decoy", text="Popular but irrelevant"),
            ),
        )
    )
    assert result.passages[0].id == "relevant"
    assert "private backend" not in result.model_dump_json()


def _text_pdf(text: str = "Evidence about Lorraine") -> bytes:
    stream = f"BT /F1 14 Tf 30 100 Td ({text}) Tj ET".encode()
    objects = (
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Length "
        + str(len(stream)).encode()
        + b" >>\nstream\n"
        + stream
        + b"\nendstream",
    )
    body = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for index, value in enumerate(objects, 1):
        offsets.append(len(body))
        body.extend(f"{index} 0 obj\n".encode() + value + b"\nendobj\n")
    xref = len(body)
    body.extend(f"xref\n0 {len(offsets)}\n0000000000 65535 f \n".encode())
    for offset in offsets[1:]:
        body.extend(f"{offset:010d} 00000 n \n".encode())
    body.extend(
        f"trailer << /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    )
    return bytes(body)


@pytest.mark.anyio
async def test_pdf_parser_preserves_native_text_and_uses_local_ocr_for_visual_pages() -> (
    None
):
    import io

    from galadril_scribe.retrieval_models import PdfParser
    from PIL import Image

    calls: list[bytes] = []

    class Ocr:
        def read(self, image: bytes) -> str:
            calls.append(image)
            with Image.open(io.BytesIO(image)) as decoded:
                assert decoded.width <= 1600 and decoded.height <= 1600
            return "Scanned evidence about Lorraine"

    parser = PdfParser(ocr=Ocr())
    native = await parser.parse(_text_pdf(), "application/pdf")
    assert native[0].text == "Evidence about Lorraine"
    assert native[0].page == 1
    assert not calls
    scanned = await parser.parse(_text_pdf(""), "application/pdf")
    assert scanned[0].page == 1
    assert "Scanned evidence" in scanned[0].text
    image = io.BytesIO()
    Image.new("RGB", (2000, 1800), "white").save(image, format="PNG")
    for mime, format in (
        ("image/png", "PNG"),
        ("image/jpeg", "JPEG"),
        ("image/webp", "WEBP"),
    ):
        content = io.BytesIO()
        Image.new("RGB", (20, 20), "white").save(content, format=format)
        units = await parser.parse(content.getvalue(), mime)
        assert units[0].text == "Scanned evidence about Lorraine"
    await parser.parse(image.getvalue(), "image/png")
    with pytest.raises(ValueError):
        await parser.parse(b"not a PDF", "application/pdf")
    with pytest.raises(ValueError):
        await parser.parse(b"image", "image/png")
    with pytest.raises(ValueError):
        await parser.parse(image.getvalue(), "text/html")


@pytest.mark.anyio
async def test_pdf_scan_encodes_a_bounded_rgb_image_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import io

    from galadril_scribe.retrieval_models import PdfParser
    from PIL import Image

    decode = Image.open

    class Ocr:
        def read(self, image: bytes) -> str:
            with decode(io.BytesIO(image), formats=("PNG",)) as normalized:
                assert normalized.size == (400, 400)
                assert normalized.mode == "RGB"
                assert normalized.getpixel((0, 0)) == (255, 255, 255)
            return "Visual evidence"

    def unexpected_decode(*_args: object, **_kwargs: object) -> Image.Image:
        pytest.fail("The native rendering must go directly to the OCR adapter")

    monkeypatch.setattr(Image, "open", unexpected_decode)
    units = await PdfParser(ocr=Ocr()).parse(_text_pdf(""), "application/pdf")
    assert units[0].text == "Visual evidence"


@pytest.mark.anyio
async def test_index_parser_accepts_the_library_upload_size_without_unbounded_text() -> (
    None
):
    from galadril_scribe.retrieval_models import PdfParser

    content = _text_pdf() + b" " * (9 * 1024 * 1024)
    parsed = await DocumentRuntime(parser=PdfParser()).parse(
        ParseDocument(
            mime="application/pdf",
            content=base64.b64encode(content).decode(),
            checksum=hashlib.sha256(content).hexdigest(),
        )
    )
    assert parsed.units[0].text == "Evidence about Lorraine"


@pytest.mark.anyio
async def test_private_document_api_has_bounded_inputs_and_no_storage_authority() -> (
    None
):
    import httpx
    from galadril_scribe.contracts import Settings
    from galadril_scribe.runtime import create_app
    from scribe_fixture_runtime import FixtureRuntime as Runtime

    async with httpx.AsyncClient() as transport:
        runtime = Runtime(
            Settings(gateway_tools_url="http://gateway/internal/chat/tools"),
            transport,
        )
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=create_app(runtime)),
            base_url="http://scribe",
        ) as client:
            content = b"public evidence"
            response = await client.post(
                "/documents/parse",
                json={
                    "mime": "text/plain",
                    "content": base64.b64encode(content).decode(),
                    "checksum": hashlib.sha256(content).hexdigest(),
                },
            )
            assert response.status_code == 200
            assert response.json()["units"][0]["text"] == content.decode()
            response = await client.post(
                "/documents/parse",
                json={"url": "http://storage/private", "tenant": "other"},
            )
            assert response.status_code == 422


def test_structural_chunks_preserve_exact_locations_and_reject_unbounded_input() -> (
    None
):
    text = (
        "Préambule\n\n"
        + "university evidence " * 50
        + "\n\nArticle 2\nAppeals require review."
    )
    chunks = structural_chunks(text, max_characters=256, overlap=32)
    assert len(chunks) > 2
    assert all(text[chunk.start : chunk.end] == chunk.text for chunk in chunks)
    assert all(len(chunk.text) <= 256 for chunk in chunks)
    assert chunks[-1].end == len(text)
    with pytest.raises(ValueError):
        structural_chunks("a" * 1048577)


@pytest.mark.parametrize("separator", ["\n", "\r\n"])
def test_record_rows_remain_complete_and_keep_source_offsets(
    separator: str,
) -> None:
    for limit in (128, 256, 2048):
        records = [
            json.dumps(
                {"key": n, "body": "é" * (limit * pct // 100)},
                ensure_ascii=False,
            )
            for n, pct in enumerate(
                (16, 68, 23, 12, 12, 72, 10, 22, 38, 48, 60)
            )
        ]
        text = separator.join(records)
        chunks = structural_chunks(
            text, max_characters=limit, overlap=limit // 8
        )
        assert [row for c in chunks for row in c.text.splitlines()] == records
        assert "".join(c.text for c in chunks) == text
        for c in chunks:
            assert text[c.start : c.end] == c.text
            assert len(c.text) <= limit


def test_record_rows_around_an_oversized_value_stay_whole() -> None:
    rows = [json.dumps({"key": "x" * n}) for n in (110, 110, 800, 140, 180)]
    source = "\n".join(rows)
    chunks = structural_chunks(source, max_characters=256, overlap=32)
    assert all(
        c.text == source[c.start : c.end] and len(c.text) <= 256 for c in chunks
    )
    assert all(sum(row in c.text for c in chunks) == 1 for row in rows[3:])
    assert any("x" * 256 in c.text for c in chunks)


def test_rank_fusion_is_deterministic_without_comparing_incompatible_scores() -> (
    None
):
    assert fuse_ranks([["a", "b"], ["b", "c"]])[0][0] == "b"
    assert len(fuse_ranks([["a", "a"], ["b"]])) == 2


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("cancel_count", "native_error"), [(2, False), (1, True)]
)
async def test_cancelled_ocr_retains_admission_until_native_work_finishes(
    cancel_count: int, native_error: bool
) -> None:
    import asyncio
    import io
    import threading

    import httpx
    from fastapi import FastAPI
    from galadril_scribe.retrieval_api import install_documents
    from galadril_scribe.retrieval_models import PdfParser
    from PIL import Image

    started = threading.Semaphore(0)
    finish = threading.Event()

    class Ocr:
        def read(self, image: bytes) -> str:
            started.release()
            if not finish.wait(timeout=5):
                raise RuntimeError("Native OCR was not released")
            if native_error:
                raise ValueError("Synthetic OCR failure")
            return "Evidence"

    content = io.BytesIO()
    Image.new("RGB", (20, 20), "white").save(content, format="PNG")
    payload = {
        "mime": "image/png",
        "content": base64.b64encode(content.getvalue()).decode(),
        "checksum": hashlib.sha256(content.getvalue()).hexdigest(),
    }

    app = FastAPI()
    install_documents(app, DocumentRuntime(parser=PdfParser(ocr=Ocr())))
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://scribe"
    ) as client:
        cancelled = asyncio.create_task(
            client.post("/documents/parse", json=payload)
        )
        active = asyncio.create_task(
            client.post("/documents/parse", json=payload)
        )
        try:
            for _ in range(2):
                assert await asyncio.to_thread(started.acquire, True, 2)
            for _ in range(cancel_count):
                cancelled.cancel()
                await asyncio.sleep(0)
            done, _ = await asyncio.wait((cancelled,), timeout=0.01)
            assert not done
            response = await client.post("/documents/parse", json=payload)
            assert response.status_code == 429
        finally:
            finish.set()
            admitted = await active
        with pytest.raises(asyncio.CancelledError):
            await cancelled
        assert admitted.status_code == (503 if native_error else 200)


@pytest.mark.anyio
async def test_ocr_rejects_an_image_under_the_wrong_declared_mime() -> None:
    import io

    from galadril_scribe.retrieval_models import PdfParser
    from PIL import Image

    class Ocr:
        def read(self, image: bytes) -> str:
            pytest.fail("A mismatched image format must never reach OCR")

    with io.BytesIO() as content:
        Image.new("RGB", (20, 20), "white").save(content, format="JPEG")
        with pytest.raises(ValueError, match="Image decoding rejected"):
            await PdfParser(ocr=Ocr()).parse(content.getvalue(), "image/png")


@pytest.mark.anyio
@pytest.mark.parametrize("invalid", ["invalid!", "à"])
async def test_invalid_visual_embedding_encoding_never_loads_weights(
    monkeypatch: pytest.MonkeyPatch, invalid: str
) -> None:
    from galadril_inference.models.embedding.qwen_vl import (
        Qwen3VLEmbeddingModel,
    )
    from galadril_scribe.retrieval_benchmarks import LocalEmbeddings

    def unexpected_load(_model: Qwen3VLEmbeddingModel, _path: str) -> None:
        pytest.fail("Invalid visual input must never load embedding weights")

    monkeypatch.setattr(Qwen3VLEmbeddingModel, "load", unexpected_load)
    with pytest.raises(ValueError, match="Invalid visual embedding encoding"):
        await LocalEmbeddings("unused").embed(
            EmbedTexts(texts=("document", "image"), images=(None, invalid))
        )


@pytest.mark.anyio
async def test_local_embeddings_preserve_sparse_image_alignment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import io

    from galadril_inference.models.embedding.qwen_vl import (
        Qwen3VLEmbeddingModel,
    )
    from galadril_scribe.retrieval_benchmarks import LocalEmbeddings
    from PIL import Image

    seen: list[tuple[str, bytes | None]] = []

    def use_fixture_weights(_model: Qwen3VLEmbeddingModel, _path: str) -> None:
        """Keep the test independent of downloaded weights."""

    def record(
        _model: Qwen3VLEmbeddingModel,
        text: str,
        *,
        query: bool,
        image: bytes | None,
    ) -> tuple[float, ...]:
        assert not query
        seen.append((text, image))
        return (1.0, 0.0)

    monkeypatch.setattr(Qwen3VLEmbeddingModel, "load", use_fixture_weights)
    monkeypatch.setattr(Qwen3VLEmbeddingModel, "embed", record)
    with io.BytesIO() as content:
        Image.new("RGB", (20, 20), "white").save(content, format="PNG")
        image = content.getvalue()
    result = await LocalEmbeddings("unused").embed(
        EmbedTexts(
            texts=("before", "image", "after"),
            images=(None, base64.b64encode(image).decode(), None),
        )
    )
    assert seen == [("before", None), ("image", image), ("after", None)]
    assert result.vectors == ((1.0, 0.0),) * 3


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("image_format", "mime"), [("PNG", "image/png"), ("PDF", "application/pdf")]
)
async def test_bundled_cpu_ocr_extracts_text_from_visual_documents(
    image_format: str, mime: str
) -> None:
    import io

    from galadril_scribe.retrieval_models import PdfParser
    from galadril_scribe.retrieval_ocr import LocalOcr
    from PIL import Image, ImageDraw, ImageFont

    image = Image.new("RGB", (1000, 300), "white")
    ImageDraw.Draw(image).text(
        (35, 45),
        "Confirmation de présence vendredi",
        fill="black",
        font=ImageFont.load_default(size=42),
    )
    content = io.BytesIO()
    image.save(content, format=image_format)

    units = await PdfParser(ocr=LocalOcr()).parse(content.getvalue(), mime)

    assert any(
        "Confirmation" in unit.text and "vendredi" in unit.text
        for unit in units
    ), units
    assert {unit.page for unit in units} == {1}


def test_native_ocr_accepts_detection_without_recognized_text(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from galadril_scribe.retrieval_ocr import LocalOcr
    from rapidocr.ch_ppocr_det import TextDetOutput

    class DetectionOnly:
        def __init__(self, *, params: dict[str, int]) -> None:
            assert params["EngineConfig.onnxruntime.inter_op_num_threads"] == 1

        def __call__(self, image: bytes, **_options: bool) -> TextDetOutput:
            assert image == b"synthetic-image"
            return TextDetOutput()

    monkeypatch.setattr("rapidocr.RapidOCR", DetectionOnly)
    assert LocalOcr().read(b"synthetic-image") == ""


if __name__ == "__main__":
    sys.exit(pytest.main([__file__]))


@pytest.mark.anyio
async def test_remote_relations_survive_failed_local_entity_proposals() -> None:
    from eru.documents import Entity
    from galadril_scribe.retrieval_contracts import ExtractFacts, ExtractPassage
    from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart
    from pydantic_ai.models.function import AgentInfo, FunctionModel

    class Knowledge(_KnowledgeFixture):
        async def entities(
            self, text: str, policy: ExtractionPolicy | None = None
        ) -> tuple[Entity, ...]:
            raise RuntimeError("private entity payload")

    def remote(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        return ModelResponse(
            parts=[
                TextPart(
                    content='{"facts":[{"subject":"Alice","subject_type":"PERSON","predicate":"visits","object":"Paris","object_type":"LOCATION","evidence":"Alice visits Paris"}]}'
                )
            ]
        )

    result = await DocumentRuntime(
        knowledge=Knowledge(), relation_model=FunctionModel(remote)
    ).extract(
        ExtractFacts(
            passages=(ExtractPassage(id="a" * 64, text="Alice visits Paris"),)
        )
    )
    assert result.passages[0].facts[0].object == "Paris"
    assert result.warnings == ("entity_extraction_skipped",)


@pytest.mark.anyio
@pytest.mark.parametrize("status", (401, 403, 429, 500))
async def test_relation_provider_failures_are_classified_without_leaking_payloads(
    status: int,
) -> None:
    from galadril_scribe.retrieval_contracts import ExtractFacts, ExtractPassage
    from pydantic_ai.exceptions import ModelHTTPError
    from pydantic_ai.messages import ModelMessage, ModelResponse
    from pydantic_ai.models.function import AgentInfo, FunctionModel

    def remote(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        raise ModelHTTPError(
            status_code=status,
            model_name="fixture",
            body={"secret": "private payload"},
        )

    result = await DocumentRuntime(
        relation_model=FunctionModel(remote)
    ).extract(
        ExtractFacts(
            passages=(ExtractPassage(id="a" * 64, text="Alice visits Paris"),)
        )
    )
    assert "graph_extraction_unavailable" in result.warnings
    assert ("graph_extraction_unauthorized" in result.warnings) == (
        status in {401, 403}
    )
    assert "private payload" not in result.model_dump_json()


@pytest.mark.anyio
async def test_slow_entity_proposals_do_not_block_remote_relations_or_queue_workers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import asyncio

    from eru.documents import Entity
    from galadril_scribe import retrieval_runtime
    from galadril_scribe.retrieval_contracts import ExtractFacts, ExtractPassage
    from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart
    from pydantic_ai.models.function import AgentInfo, FunctionModel

    release = asyncio.Event()
    calls: list[str] = []

    class Knowledge(_KnowledgeFixture):
        async def entities(
            self, text: str, policy: ExtractionPolicy | None = None
        ) -> tuple[Entity, ...]:
            calls.append(text)
            await release.wait()
            return ()

    def remote(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        return ModelResponse(
            parts=[
                TextPart(
                    content='{"facts":[{"subject":"Alice","subject_type":"PERSON","predicate":"visits","object":"Paris","object_type":"LOCATION","evidence":"Alice visits Paris"}]}'
                )
            ]
        )

    monkeypatch.setattr(
        retrieval_runtime, "_ENTITY_PROPOSAL_TIMEOUT", 0.01, raising=False
    )
    runtime = DocumentRuntime(
        knowledge=Knowledge(), relation_model=FunctionModel(remote)
    )
    request = ExtractFacts(
        passages=(ExtractPassage(id="a" * 64, text="Alice visits Paris"),)
    )
    try:
        first = await asyncio.wait_for(runtime.extract(request), timeout=1)
        second = await asyncio.wait_for(runtime.extract(request), timeout=1)
        assert calls == ["Alice visits Paris"]
        assert first.passages[0].facts and second.passages[0].facts
        assert (
            first.warnings == second.warnings == ("entity_extraction_skipped",)
        )
    finally:
        release.set()
        await asyncio.sleep(0)


@pytest.mark.anyio
async def test_images_without_ocr_text_still_produce_a_searchable_unit() -> (
    None
):
    import io

    from galadril_scribe.retrieval_models import PdfParser
    from PIL import Image

    class EmptyOcr:
        def read(self, image: bytes) -> str:
            return ""

    content = io.BytesIO()
    Image.new("RGB", (20, 20), "white").save(content, format="PNG")
    units = await PdfParser(ocr=EmptyOcr()).parse(
        content.getvalue(), "image/png"
    )
    assert len(units) == 1
    assert units[0].text == "[Image]"


def test_visual_embedding_batches_reject_misaligned_and_query_images() -> None:
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        EmbedTexts(texts=("cat", "dog"), images=("aGVsbG8=",))
    with pytest.raises(ValidationError):
        EmbedTexts(texts=("cat",), query=True, images=("aGVsbG8=",))


@pytest.mark.anyio
async def test_visual_vectors_are_not_reused_as_text_only_memory() -> None:
    document_inputs: list[tuple[str, ...]] = []

    class Embedder:
        async def embed(self, request: EmbedTexts) -> EmbeddedTexts:
            if not request.query and not request.images:
                document_inputs.append(request.texts)
            return EmbeddedTexts(
                profile_id="a" * 64, vectors=((1.0, 0.0),) * len(request.texts)
            )

    runtime = DocumentRuntime(embedder=Embedder(), private_memory=True)
    evidence = "Synthetic evidence"
    ranking = RankPassages(
        query="What evidence was presented?",
        passages=(Passage(id="a" * 64, text=evidence),),
        strategy="hipporag2",
        recognized=Recognition(),
    )
    try:
        await runtime.embed(EmbedTexts(texts=(evidence,), images=("aGVsbG8=",)))
        first = await runtime.rank(ranking)
        assert first.engine == "hipporag2-official"
        assert document_inputs == [(evidence,)]

        second = await runtime.rank(ranking)
        assert second.engine == "hipporag2-official"
        assert document_inputs == [(evidence,)]
    finally:
        await runtime.close()


@pytest.mark.anyio
async def test_text_only_reranking_cannot_erase_visual_relevance() -> None:
    class Reranker:
        profile_id = "text-only"

        async def scores(
            self, query: str, documents: tuple[str, ...]
        ) -> tuple[float, ...]:
            return tuple(0.0 for _ in documents)

    result = await DocumentRuntime(reranker=Reranker()).rank(
        RankPassages(
            query="chat",
            min_relevance=0.3,
            passages=(
                Passage(id="cat", text="P", dense_score=0.8, visual=True),
                Passage(id="text", text="irrelevant", dense_score=0.8),
            ),
        )
    )
    assert [(hit.id, hit.score) for hit in result.passages] == [("cat", 0.8)]


@pytest.mark.anyio
async def test_embedding_api_accepts_bounded_visual_payloads_larger_than_text_budget() -> (
    None
):
    import httpx
    from fastapi import FastAPI
    from galadril_scribe.retrieval_api import install_documents

    class Embedder:
        async def embed(self, request: EmbedTexts) -> EmbeddedTexts:
            assert request.texts == ("P",)
            assert request.images == ("a" * 2_100_000,)
            return EmbeddedTexts(profile_id="a" * 64, vectors=((1.0, 0.0),))

    app = FastAPI()
    install_documents(app, DocumentRuntime(embedder=Embedder()))
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://scribe"
    ) as client:
        response = await client.post(
            "/documents/embed",
            json={"texts": ["P"], "images": ["a" * 2_100_000]},
        )
    assert response.status_code == 200
    assert response.json()["vectors"] == [[1.0, 0.0]]


@pytest.mark.anyio
@pytest.mark.parametrize("slots", [1, 2])
async def test_private_projection_slots_are_bounded_and_cancel_safe(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, slots: int
) -> None:
    import asyncio

    from galadril_scribe.private_context import PrivateContextProcessor
    from galadril_scribe.redaction import (
        PRIVATE_MODEL_ASSETS,
        RedactionCapacity,
        RedactionRuntime,
    )

    for asset in PRIVATE_MODEL_ASSETS:
        (tmp_path / asset).touch()
    for bad in (0, 3):
        with pytest.raises(ValueError):
            PrivateContextProcessor(str(tmp_path), workers=bad)
    processor = (
        PrivateContextProcessor(str(tmp_path))
        if slots == 1
        else PrivateContextProcessor(str(tmp_path), workers=slots)
    )
    entered: asyncio.Queue[bytes] = asyncio.Queue()
    release = asyncio.Event()
    calls = {json.dumps([["text", str(i)]]).encode(): str(i) for i in range(5)}

    async def isolated(
        self: RedactionRuntime,
        payload: bytes,
        module: str,
        timeout: int,
        *,
        cwd: Path | None = None,
    ) -> bytes:
        assert cwd == tmp_path and module.endswith(".private_worker")
        assert timeout == 120
        entered.put_nowait(payload)
        await release.wait()
        return json.dumps(["projected-" + calls[payload]]).encode()

    monkeypatch.setattr(RedactionRuntime, "_worker", isolated)

    async def run(index: int) -> str:
        return await processor.project_document(
            "text/plain", str(index).encode(), ""
        )

    async with asyncio.timeout(5), asyncio.TaskGroup() as group:
        tasks = [group.create_task(run(i)) for i in range(4)]
        for i in range(slots):
            assert calls[await entered.get()] == str(i)
        assert entered.empty() and processor.runtime.private_waiters == 4
        with pytest.raises(RedactionCapacity):
            await run(4)
        tasks[-1].cancel()
        tasks[0].cancel()
        assert calls[await entered.get()] == str(slots)
        release.set()
    assert tasks[0].cancelled() and tasks[-1].cancelled()
    assert [t.result() for t in tasks[1:3]] == ["projected-1", "projected-2"]
    assert processor.runtime.private_waiters == 0
    assert await run(4) == "projected-4"


@pytest.mark.anyio
@pytest.mark.parametrize("mime", ["text/plain", "application/pdf"])
async def test_private_parse_indexes_only_projected_text(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    mime: Literal["text/plain", "application/pdf"],
) -> None:
    from galadril_scribe.private_context import PrivateContextProcessor
    from galadril_scribe.redaction import RedactionRuntime

    pdf = mime == "application/pdf"
    original = (
        b"%PDF-1.7 Marie Testot" if pdf else b"Marie Testot conteste le refus."
    )
    request = ParseDocument(
        mime=mime,
        checksum=hashlib.sha256(original).hexdigest(),
        content=base64.b64encode(original).decode(),
        pseudonymized=True,
    )
    for file in (
        "gliner_config.json",
        "model.safetensors",
        "spm.model",
        "config.json",
        "tokenizer_config.json",
    ):
        (tmp_path / file).touch()

    async def project(
        self: RedactionRuntime, batch: tuple[tuple[str, str], ...], model: str
    ) -> tuple[str, ...]:
        source = (
            ("pdf", request.content) if pdf else ("text", original.decode())
        )
        assert batch == (source,)
        assert model == str(tmp_path)
        return (
            "M. T. conteste le refus.\f\fAnnexe"
            if pdf
            else "M. T. conteste le refus.",
        )

    monkeypatch.setattr(RedactionRuntime, "run_private", project)
    with pytest.raises(ValueError, match="privacy preprocessing"):
        await DocumentRuntime().parse(request)
    parsed = await DocumentRuntime(
        private_context=PrivateContextProcessor(str(tmp_path))
    ).parse(request)
    assert parsed.parser_revision == "private-v1"
    assert [(unit.text, unit.page) for unit in parsed.units] == (
        [("M. T. conteste le refus.", 1), ("Annexe", 3)]
        if pdf
        else [("M. T. conteste le refus.", None)]
    )


_PRIVATE_WORKER_HARNESS = """
import contextlib
import resource
import sys
from types import ModuleType

from galadril_scribe.private_worker import main

def one_thread(count):
    assert count == 1

class FixtureModel:
    @classmethod
    def from_pretrained(cls, directory, **options):
        assert options == {
            "local_files_only": True, "map_location": "cpu",
            "strict": True, "low_cpu_mem_usage": True,
        }
        assert resource.getrlimit(resource.RLIMIT_CORE) == (0, 0)
        assert resource.getrlimit(resource.RLIMIT_CPU)[0] <= 100
        assert resource.getrlimit(resource.RLIMIT_AS)[0] <= 5 * 1024**3
        print("fixture model loaded")
        return cls()

    def eval(self):
        return self

    def predict_entities(self, text, labels, *, threshold):
        assert resource.getrlimit(resource.RLIMIT_FSIZE) == (0, 0)
        assert labels == ["person"] and threshold == 0.7
        assert text.startswith("Marie Testot")
        prediction = {"start": 0, "end": 12, "text": "Marie Testot",
                      "label": "person", "score": 0.9}
        if sys.argv[1] == "wrong-label":
            prediction["label"] = "location"
        elif sys.argv[1] == "stale-span":
            prediction["text"] = "Anne Dupont"
        elif sys.argv[1] == "boolean-offset":
            prediction["start"] = False
        return [prediction]

gliner = ModuleType("gliner")
gliner.GLiNER = FixtureModel
sys.modules["gliner"] = gliner
torch = ModuleType("torch")
torch.set_num_threads = one_thread
torch.set_num_interop_threads = one_thread
torch.inference_mode = contextlib.nullcontext
sys.modules["torch"] = torch

if sys.argv[1] == "exhausted":
    def unexpected_pdf(_data):
        print("PDF parser entered after exhausting the text budget")
        raise AssertionError

    pdfium = ModuleType("pypdfium2")
    pdfium.PdfDocument = unexpected_pdf
    sys.modules["pypdfium2"] = pdfium

main()
"""


@pytest.mark.skipif(
    sys.platform != "linux", reason="Uses real Linux resource limits"
)
@pytest.mark.parametrize(
    "detector",
    ["valid", "wrong-label", "stale-span", "boolean-offset", "exhausted"],
)
def test_private_worker_projects_only_provenanced_spans(
    tmp_path: Path, detector: str
) -> None:
    original = "Marie Testot lit le dossier."
    batch = [("text", original)]
    if detector == "exhausted":
        batch = [("text", "a" * 65536)] * 3 + [
            ("pdf", base64.b64encode(_text_pdf()).decode())
        ]
    completed = subprocess.run(
        [sys.executable, "-c", _PRIVATE_WORKER_HARNESS, detector],
        cwd=tmp_path,
        input=json.dumps(batch).encode(),
        capture_output=True,
        check=False,
        timeout=10,
        env={
            "PATH": os.defpath,
            "PYTHONPATH": os.pathsep.join(
                path for path in sys.path if os.path.isabs(path)
            ),
            "PYTHONSAFEPATH": "1",
        },
    )
    assert original.encode() not in completed.stdout + completed.stderr
    assert completed.stderr.strip() == b"fixture model loaded"
    if detector == "valid":
        assert completed.returncode == 0
        assert completed.stdout == b'["M. T. lit le dossier."]'
    else:
        assert completed.returncode == 1
        assert not completed.stdout


def test_private_worker_reads_admitted_pdf_text_within_the_batch_budget() -> (
    None
):
    from galadril_scribe.private_worker import read_private_sources

    encoded = base64.b64encode(_text_pdf()).decode()
    assert read_private_sources(
        (("text", "Cover sheet"), ("pdf", encoded))
    ) == [
        "Cover sheet",
        "Evidence about Lorraine",
    ]

    with pytest.raises(ValueError, match="Private PDF text limit"):
        read_private_sources(
            (
                ("text", "a" * 65536),
                ("text", "a" * 65536),
                ("text", "b" * (65536 - 8)),
                ("pdf", encoded),
            )
        )
    with pytest.raises(ValueError, match="Private PDF exceeds limits"):
        read_private_sources(
            (("pdf", base64.b64encode(b"Not a PDF").decode()),)
        )
    with pytest.raises(ValueError, match="requires a readable text layer"):
        read_private_sources(
            (("pdf", base64.b64encode(_text_pdf("")).decode()),)
        )


@pytest.mark.parametrize("size", [0, 1, 383, 384, 385, 925, 1260, 3333])
def test_private_page_keeps_exact_windows_and_masks(size: int) -> None:
    from galadril_scribe.private_names import pseudonymize
    from galadril_scribe.private_worker import project_page

    source = (
        "Une réponse de Camille Dupont le 8 août. contact@example.test " * 60
    )[:size]
    expected: list[str] = []
    calls: list[list[str]] = []

    def detect(text: str) -> list[tuple[int, int]]:
        expected.append(text)
        start = text.find("Camille Dupont")
        return [] if start < 0 else [(start, start + len("Camille Dupont"))]

    reference = pseudonymize(source, detect)

    class Detector:
        def eval(self) -> object:
            return self

        def predict_entities(
            self, text: str, labels: list[str], *, threshold: float
        ) -> object:
            assert labels == ["person"] and threshold == 0.7
            calls.append([text])
            return self.predictions(text)

        def predictions(self, text: str) -> list[dict[str, object]]:
            start = text.find("Camille Dupont")
            if start == -1:
                return []
            return [
                dict(
                    start=start,
                    end=start + 14,
                    label="person",
                    text="Camille Dupont",
                )
            ]

        def inference(
            self,
            texts: list[str],
            labels: list[str],
            *,
            threshold: float,
            batch_size: int,
        ) -> object:
            assert labels == ["person"] and threshold == 0.7
            assert 2 <= batch_size == len(texts) <= 4
            calls.append(texts)
            return [self.predictions(text) for text in texts]

    assert project_page(Detector(), source) == reference
    assert [t for batch in calls for t in batch] == expected
    assert len(calls) == (len(expected) + 3) // 4


@pytest.mark.parametrize(
    "mode", ["short", "extra", "stale", "label", "offset", "mutated"]
)
def test_private_page_rejects_mismatched_detector_rows(mode: str) -> None:
    from galadril_scribe.private_worker import project_page

    class Detector:
        def eval(self) -> object:
            return self

        def predict_entities(
            self, text: str, labels: list[str], *, threshold: float
        ) -> object:
            raise AssertionError("Do not release or retry a malformed batch")

        def inference(
            self,
            texts: list[str],
            labels: list[str],
            *,
            threshold: float,
            batch_size: int,
        ) -> object:
            assert len(texts) == 2
            empty: list[dict[str, object]] = []
            if mode == "short":
                return [empty]
            if mode == "extra":
                return [empty, empty, empty]
            if mode == "mutated":
                texts[1] = "XX" + texts[1][2:]
            return [
                [],
                [
                    dict(
                        start=False if mode == "offset" else 0,
                        end=2,
                        label="place" if mode == "label" else "person",
                        text="XX" if mode == "stale" else texts[1][:2],
                    )
                ],
            ]

    with pytest.raises(ValueError):
        project_page(Detector(), "Le greffe a répondu. " * 22)


def test_private_projection_masks_contact_and_abbreviated_names() -> None:
    from galadril_scribe.private_names import pseudonymize

    source = "R. Tesson et Dorian Ribel écrivent à contact@example.test ou au +33 1 23 45 67 89."

    def detect(text: str) -> list[tuple[int, int]]:
        name = "Dorian Ribel"
        start = text.index(name)
        return [(start, start + len(name))]

    assert (
        pseudonymize(source, detect)
        == "R. T. et D. R. écrivent à [REDACTED] ou au [REDACTED]."
    )


def test_private_projection_isolates_a_masked_record_from_its_neighbors() -> (
    None
):
    from galadril_scribe.context_budget import passage_receipts
    from galadril_scribe.private_names import pseudonymize

    secret = "17 avenue du Port"
    stamps = ["entry" + digit * 32 for digit in "abcd"]
    rows = [
        json.dumps({"receipt": stamp, "text": secret if i == 1 else "x" * 115})
        for i, stamp in enumerate(stamps)
    ]
    text = pseudonymize("\n".join(rows), lambda _: [])
    assert secret not in text and "[REDACTED]" in text
    chunks = structural_chunks(text, max_characters=256, overlap=32)
    assert "".join(c.text for c in chunks) == text
    assert {key for c in chunks for key in passage_receipts(c.text)} == {
        hashlib.sha256(stamp.encode()).hexdigest()
        for i, stamp in enumerate(stamps)
        if i != 1
    }


def test_private_model_directory_refuses_symlinked_assets(
    tmp_path: Path,
) -> None:
    from galadril_scribe.redaction import private_model_directory

    directory = tmp_path / "model"
    directory.mkdir()
    for name in (
        "gliner_config.json",
        "config.json",
        "tokenizer_config.json",
        "spm.model",
    ):
        (directory / name).touch()
    weights = tmp_path / "weights"
    weights.touch()
    (directory / "model.safetensors").symlink_to(weights)
    with pytest.raises(ValueError, match="model assets"):
        private_model_directory(str(directory))
    (directory / "model.safetensors").unlink()
    (directory / "model.safetensors").touch()
    assert private_model_directory(str(directory)) == directory.resolve()


@pytest.mark.anyio
async def test_protected_embedding_drains_native_child_before_terminal_response() -> (
    None
):
    import asyncio
    import threading
    import time

    import httpx
    from fastapi import FastAPI
    from galadril_scribe.retrieval_api import install_documents
    from galadril_scribe.retrieval_models import run_owned_native

    started = asyncio.Event()
    release = threading.Event()
    loop = asyncio.get_running_loop()

    def native() -> EmbeddedTexts:
        loop.call_soon_threadsafe(started.set)
        if not release.wait(5):
            raise TimeoutError("test native worker failed to drain")
        return EmbeddedTexts(profile_id="a" * 64, vectors=((1.0,),))

    class Runtime(DocumentRuntime):
        async def embed(self, request: EmbedTexts) -> EmbeddedTexts:
            return await run_owned_native(native)

    app = FastAPI()
    install_documents(app, Runtime())
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://scribe"
    ) as client:
        request_id = "a" * 32

        def headers(duration_ms: int) -> dict[str, str]:
            return {
                "x-galadril-effect-deadline": str(
                    time.time_ns() // 1_000_000 + duration_ms
                ),
                "x-galadril-effect-request-id": request_id,
            }

        pending = asyncio.create_task(
            client.post(
                "/documents/embed",
                json={"texts": ["native"]},
                headers=headers(500),
            )
        )
        try:
            await asyncio.wait_for(started.wait(), 2)
            await asyncio.sleep(0.55)
            assert not pending.done()
        finally:
            release.set()
        timed_out = await asyncio.wait_for(pending, 2)
        assert timed_out.status_code == 408
        assert "x-galadril-effect-complete-id" not in timed_out.headers

        completed = await client.post(
            "/documents/embed",
            json={"texts": ["native"]},
            headers=headers(1000),
        )
        assert completed.status_code == 200
        assert completed.headers["x-galadril-effect-complete-id"] == request_id


@pytest.mark.anyio
async def test_protected_provider_disables_hidden_retries_without_mutating_the_catalogue() -> (
    None
):
    import time

    from fastapi import Request
    from galadril_scribe.gol_transport import (
        bounded_provider_model,
        scientific_effect_window,
    )
    from pydantic_ai.models.openai import OpenAIChatModel
    from pydantic_ai.providers.openai import OpenAIProvider

    model = OpenAIChatModel(
        "fixture",
        provider=OpenAIProvider(base_url="http://provider", api_key="fixture"),
    )
    retries = model.client.max_retries
    incoming = Request(
        {
            "type": "http",
            "headers": [
                (b"x-galadril-effect-request-id", b"a" * 32),
                (
                    b"x-galadril-effect-deadline",
                    str(time.time_ns() // 1_000_000 + 2000).encode(),
                ),
            ],
        }
    )
    async with scientific_effect_window(incoming):
        selected = bounded_provider_model(model)
        assert isinstance(selected, OpenAIChatModel)
        assert selected.client.max_retries == 0
        assert selected.client.base_url == model.client.base_url
    assert model.client.max_retries == retries
    assert bounded_provider_model(model) is model
