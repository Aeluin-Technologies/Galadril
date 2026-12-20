"""Workload routes for Gateway document operations and Vision indexing."""

import asyncio
from typing import TypeVar

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import Response
from galadril_ontology.effect_deadline import EFFECT_COMPLETE_HEADER
from pydantic import BaseModel, ValidationError
from structlog.stdlib import get_logger

from galadril_scribe.gol_transport import scientific_effect_window
from galadril_scribe.model_gateway import model_tenant
from galadril_scribe.retrieval_contracts import (
    EmbedTexts,
    ExtractFacts,
    ParseDocument,
    RankPassages,
    RecognizeFacts,
)
from galadril_scribe.retrieval_runtime import DocumentRuntime

T = TypeVar("T", bound=BaseModel)


def install_documents(app: FastAPI, runtime: DocumentRuntime) -> None:
    active = 0
    background = 0

    async def payload(
        incoming: Request, contract: type[T], limit: int = 2097152
    ) -> T:
        body = bytearray()
        try:
            async with asyncio.timeout(30):
                async for part in incoming.stream():
                    if len(body) + len(part) > limit:
                        raise HTTPException(
                            413, "Document request exceeds limit"
                        )
                    body.extend(part)
            return contract.model_validate_json(body)
        except ValidationError:
            raise HTTPException(422, "Document request rejected") from None
        except TimeoutError:
            raise HTTPException(408, "Document request timed out") from None

    async def execute(operation: str, request: BaseModel) -> Response:
        nonlocal active, background
        interactive = (
            isinstance(request, (RankPassages, RecognizeFacts))
            or isinstance(request, EmbedTexts)
            and request.query
        )
        if active >= 4 or not interactive and background >= 2:
            raise HTTPException(429, "Document runtime capacity exceeded")
        active += 1
        if not interactive:
            background += 1
        try:
            async with asyncio.timeout(180):
                match request:
                    case ParseDocument():
                        result = await runtime.parse(request)
                    case EmbedTexts():
                        result = await runtime.embed(request)
                    case ExtractFacts():
                        result = await runtime.extract(request)
                    case RankPassages():
                        result = await runtime.rank(request)
                    case RecognizeFacts():
                        result = await runtime.recognize(request)
                    case _:
                        raise ValueError("Unknown document operation")
            return Response(
                result.model_dump_json(
                    exclude_none=isinstance(request, EmbedTexts)
                ),
                media_type="application/json",
            )
        except Exception as error:
            get_logger().warning(
                "documents.operation.failed",
                operation=operation,
                error_type=type(error).__name__,
            )
            raise HTTPException(503, "Document operation unavailable") from None
        finally:
            active -= 1
            if not interactive:
                background -= 1

    @app.post("/documents/parse")
    async def parse(incoming: Request) -> Response:
        with model_tenant(incoming.headers.get("x-galadril-model-tenant")):
            return await execute(
                "parse", await payload(incoming, ParseDocument, 35_000_000)
            )

    @app.post("/documents/embed")
    async def embed(incoming: Request) -> Response:
        async with scientific_effect_window(incoming) as request_id:
            with model_tenant(incoming.headers.get("x-galadril-model-tenant")):
                response = await execute(
                    "embed", await payload(incoming, EmbedTexts, 36_000_000)
                )
        if request_id is not None:
            response.headers[EFFECT_COMPLETE_HEADER] = request_id
        return response

    @app.post("/pipeline/embed")
    async def pipeline_embedding(incoming: Request) -> Response:
        """Accept only a correlated, single-text Vision indexing effect."""
        async with scientific_effect_window(incoming) as request_id:
            if request_id is None:
                raise HTTPException(422, "Missing indexing effect")
            request = await payload(incoming, EmbedTexts, 131072)
            if (
                request.purpose != "entity"
                or request.query
                or request.execution_id is None
            ):
                raise HTTPException(422, "Invalid indexing effect")
            with model_tenant(incoming.headers.get("x-galadril-model-tenant")):
                response = await execute("embed", request)
        response.headers[EFFECT_COMPLETE_HEADER] = request_id
        return response

    @app.post("/documents/extract")
    async def extract(incoming: Request) -> Response:
        async with scientific_effect_window(incoming) as request_id:
            with model_tenant(incoming.headers.get("x-galadril-model-tenant")):
                response = await execute(
                    "extract", await payload(incoming, ExtractFacts)
                )
        if request_id is not None:
            response.headers[EFFECT_COMPLETE_HEADER] = request_id
        return response

    @app.post("/documents/rank")
    async def rank(incoming: Request) -> Response:
        request = await payload(incoming, RankPassages, 8388608)
        if (
            request.strategy == "hipporag2"
            and request.embedding_profile is None
        ):
            raise HTTPException(422, "Missing graph profile")
        with model_tenant(incoming.headers.get("x-galadril-model-tenant")):
            return await execute("rank", request)

    @app.post("/documents/recognize")
    async def recognize(incoming: Request) -> Response:
        with model_tenant(incoming.headers.get("x-galadril-model-tenant")):
            return await execute(
                "recognize", await payload(incoming, RecognizeFacts)
            )
