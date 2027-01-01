"""Choose recorded or explicit OpenAI inference for the same Scribe service."""

import os
from pathlib import Path

import httpx
import uvloop
from galadril_scribe.contracts import Settings
from galadril_scribe.main import serve
from galadril_scribe.retrieval_contracts import (
    ExtractedFacts,
    ExtractFacts,
    PassageFacts,
    RecognizedFacts,
    RecognizeFacts,
)
from galadril_scribe.retrieval_models import PdfParser
from galadril_scribe.retrieval_ocr import LocalOcr
from galadril_scribe.retrieval_runtime import DocumentRuntime
from galadril_scribe.sandbox import Sandbox
from retrieval_benchmark import CachedEmbedder, CachedReranker, load_benchmark
from scribe_fixture_runtime import FixtureRuntime as Runtime
from workload_probe import probe


class FixtureDocuments(DocumentRuntime):
    __slots__ = ("data",)

    def __init__(self) -> None:
        self.data = load_benchmark()
        super().__init__(
            embedder=CachedEmbedder(self.data),
            reranker=CachedReranker(self.data),
            parser=PdfParser(),
        )

    async def extract(self, request: ExtractFacts) -> ExtractedFacts:
        documents = {
            document.text: document for document in self.data.documents
        }
        return ExtractedFacts(
            passages=tuple(
                PassageFacts(
                    id=item.id,
                    facts=documents[item.text].facts
                    if item.text in documents
                    else (),
                )
                for item in request.passages
            )
        )

    async def recognize(self, request: RecognizeFacts) -> RecognizedFacts:
        try:
            facts = {
                fact.model_dump_json()
                for fact in self.data.recognized(request.query)
            }
        except StopIteration:
            return RecognizedFacts(warnings=("recognition_unavailable",))
        return RecognizedFacts(
            indices=tuple(
                index
                for index, item in enumerate(request.facts)
                if item.fact.model_dump_json() in facts
            )[:5]
        )


def factory(
    settings: Settings, client: httpx.AsyncClient, sandbox: Sandbox
) -> Runtime:
    mode = os.environ.get("GALADRIL_E2E_QUALIFICATION")
    if mode == "draft":
        os.environ.pop("SCRIBE_OPENAI_API_KEY", None)
    runtime = Runtime(settings, client, sandbox=sandbox)
    if mode is None:
        runtime.documents = FixtureDocuments()
        return runtime
    if (
        settings.document_model_cache
        or settings.document_remote_relations
        or settings.document_extraction_model is not None
        or settings.chatgpt_enabled
    ):
        raise ValueError("Invalid qualification configuration")
    if mode == "registry":
        if (
            set(settings.models) != {"registry"}
            or settings.models["registry"].provider != "registry"
            or settings.openai_api_key
        ):
            raise ValueError("Only Registry inference is admitted")
    elif mode == "lexical":
        if runtime.models or settings.openai_api_key:
            raise ValueError("Model-free retrieval required")
    elif (
        mode != "draft"
        or settings.default_model != "openai"
        or set(settings.models) != {"openai"}
        or settings.models["openai"].provider != "openai"
    ):
        raise ValueError("Invalid qualification provider")
    if mode in ("lexical", "draft"):
        # The isolated stack has no Registry OCR broker. Parse the actual
        # originals with the same offline engine as the extraction snapshot.
        runtime.documents.parser = PdfParser(ocr=LocalOcr())
    return runtime


if __name__ == "__main__":
    probe("scribe")
    if os.environ.get("GALADRIL_E2E_QUALIFICATION") == "draft":
        secret = Path("/run/secrets/qualification-openai")
        os.environ["SCRIBE_OPENAI_API_KEY"] = secret.read_text().strip()
    uvloop.run(serve(runtime_factory=factory))
