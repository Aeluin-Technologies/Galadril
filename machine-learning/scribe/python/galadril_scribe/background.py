"""Background execution owns model work independently from HTTP consumers."""

import asyncio
import hmac
import json
from collections.abc import AsyncGenerator, Callable
from contextlib import (
    AbstractAsyncContextManager,
    aclosing,
    asynccontextmanager,
)
from typing import TYPE_CHECKING, Literal

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from structlog.stdlib import get_logger

from galadril_scribe.contracts import GenerationRequest
from galadril_scribe.interactions import AnswerSubmission, InteractionFailure
from galadril_scribe.model_gateway import model_tenant
from galadril_scribe.registry_workflow import (
    TextGeneration,
    select_text_generation,
)

if TYPE_CHECKING:
    from galadril_scribe.runtime import Runtime

logger = get_logger(__name__)
_CONTENT_BATCH_BYTES = 3072
_CONTENT_FRAGMENT_CHARS = _CONTENT_BATCH_BYTES // 6


def _request_stop(task: asyncio.Task[object] | None) -> None:
    """Leave the generation owner free to finish asynchronous cancellation cleanup."""
    if task is not None and not task.cancelling():
        task.cancel()


def lifespan(
    runtime: "Runtime",
) -> Callable[[FastAPI], AbstractAsyncContextManager[None]]:
    @asynccontextmanager
    async def context(app: FastAPI) -> AsyncGenerator[None, None]:
        yield
        tasks = [task for _, task in tuple(runtime.jobs.values())]
        for task in tasks:
            _request_stop(task)
        await asyncio.gather(*tasks, return_exceptions=True)
        await runtime.documents.close()

    return context


async def deliver(
    runtime: "Runtime",
    request: GenerationRequest,
    sequence: int,
    kind: str,
    content: str = "",
) -> None:
    """Keep all retries of one callback inside the 45-second generation lease."""
    endpoint = (
        runtime.settings.gateway_tools_url.removesuffix("/tools") + "/events"
    )
    # A plugin callback rebuilds the authorized GOL neighborhood before commit.
    timeout = 30 if request.plugin_root is not None else 10
    deadline = asyncio.get_running_loop().time() + 40
    for attempt in range(3):
        try:
            async with asyncio.timeout_at(deadline):
                response = await runtime.client.post(
                    endpoint,
                    headers={
                        "authorization": "Bearer "
                        + request.capability.get_secret_value()
                    },
                    json={
                        "generationId": request.id,
                        "sequence": sequence,
                        "kind": kind,
                        "content": content,
                    },
                    timeout=timeout,
                )
            if response.status_code == 200:
                return
            logger.warning(
                "scribe.callback.rejected",
                generation_id=request.id,
                sequence=sequence,
                kind=kind,
                status_code=response.status_code,
            )
            if response.status_code < 500:
                raise RuntimeError("Generation is no longer authorized")
        except httpx.TransportError:
            pass
        if attempt < 2:
            await asyncio.sleep(0.25 * (attempt + 1))
    raise RuntimeError("Generation persistence unavailable")


async def execute(
    runtime: "Runtime",
    request: GenerationRequest,
    workflow: TextGeneration | None = None,
) -> None:
    """Own the model stream and callback tasks for the admitted generation."""
    worker = asyncio.current_task()
    phase: Literal["heartbeat", "model", "callback", "settlement"] = "heartbeat"
    lock = asyncio.Lock()

    async def heartbeat() -> None:
        try:
            while True:
                await asyncio.sleep(2)
                async with lock:
                    await deliver(runtime, request, 0, "heartbeat")
        except Exception:
            _request_stop(worker)

    sequence = 0
    pending: list[str] = []
    pending_bytes = 0

    async def persist(kind: str, content: str = "") -> None:
        nonlocal sequence
        # Advance only after acknowledgement; a failed delivery keeps its cursor
        # for an identical retry or an explicit lease failure.
        await deliver(runtime, request, sequence + 1, kind, content)
        sequence += 1

    async def flush() -> None:
        nonlocal pending_bytes
        if pending:
            await persist("content", "".join(pending))
            pending.clear()
            pending_bytes = 0

    async def emit(kind: str, content: str = "") -> None:
        """Reserve callback envelope space within a 4 KiB Gateway body limit."""
        nonlocal pending_bytes, phase
        async with lock:
            if kind == "content":
                # One JSON character can expand to six bytes after escaping.
                for offset in range(0, len(content), _CONTENT_FRAGMENT_CHARS):
                    fragment = content[
                        offset : offset + _CONTENT_FRAGMENT_CHARS
                    ]
                    encoded_bytes = (
                        len(json.dumps(fragment, ensure_ascii=False).encode())
                        - 2
                    )
                    if pending_bytes + encoded_bytes > _CONTENT_BATCH_BYTES:
                        await flush()
                    pending.append(fragment)
                    pending_bytes += encoded_bytes
                    if pending_bytes >= _CONTENT_BATCH_BYTES:
                        await flush()
            else:
                await flush()
                # Only the owning stream publishes terminal events. Buffered
                # output flushes still belong to the preceding callback phase.
                if kind in {"completed", "failed"}:
                    phase = "settlement"
                await persist(kind, content)

    async def interval_flush() -> None:
        try:
            while True:
                await asyncio.sleep(0.1)
                async with lock:
                    await flush()
        except Exception:
            _request_stop(worker)

    async def progress(operation: str) -> None:
        await emit("tool", operation)

    try:
        stream = (
            workflow.stream(runtime, request)
            if workflow
            else runtime.stream(request)
        )
        async with aclosing(stream) as chunks:
            await deliver(runtime, request, 0, "heartbeat")
            monitor = asyncio.create_task(heartbeat())
            flusher = asyncio.create_task(interval_flush())
            runtime.progress[request.id] = progress
            try:
                phase = "model"
                async for chunk in chunks:
                    phase = "callback"
                    await emit(chunk.kind, chunk.content)
                    phase = "model"
                phase = "settlement"
            finally:
                runtime.progress.pop(request.id, None)
                monitor.cancel()
                flusher.cancel()
                await asyncio.gather(monitor, flusher, return_exceptions=True)
    except asyncio.CancelledError:
        logger.info("scribe.background.cancelled")
    except Exception:
        logger.warning("scribe.background.failed", phase=phase)
        try:
            await deliver(runtime, request, sequence + 1, "failed")
        except Exception:
            logger.warning("scribe.background.terminal_unavailable")


def install_generations(app: FastAPI, runtime: "Runtime") -> None:
    @app.post("/generations")
    async def submit(incoming: Request) -> JSONResponse:
        body = bytearray()
        try:
            async with asyncio.timeout(30):
                async for part in incoming.stream():
                    if len(body) + len(part) > 1048576:
                        raise HTTPException(413, "Request exceeds limit")
                    body.extend(part)
        except TimeoutError:
            raise HTTPException(408, "Request timed out") from None
        try:
            request = GenerationRequest.model_validate_json(body)
        except ValidationError:
            raise HTTPException(422, "Request rejected") from None
        key = request.capability.get_secret_value()
        existing = runtime.jobs.get(request.id)
        if existing is not None:
            if not hmac.compare_digest(existing[0], key):
                raise HTTPException(409, "Generation unavailable")
            return JSONResponse({"id": request.id}, status_code=202)
        try:
            with model_tenant(incoming.headers.get("x-galadril-model-tenant")):
                workflow = select_text_generation(runtime, request)
            if workflow is None:
                runtime.select_model(request)
        except ValueError:
            raise HTTPException(422, "Model selection rejected") from None
        try:
            runtime.reserve()
        except RuntimeError:
            raise HTTPException(429, "Runtime capacity exceeded") from None
        with model_tenant(incoming.headers.get("x-galadril-model-tenant")):
            task = asyncio.create_task(execute(runtime, request, workflow))
        runtime.jobs[request.id] = (key, task)

        def finished(completed: asyncio.Task[None]) -> None:
            runtime.jobs.pop(request.id, None)
            runtime.release()
            if not completed.cancelled() and completed.exception() is not None:
                logger.warning("scribe.background.task_failed")

        task.add_done_callback(finished)
        return JSONResponse({"id": request.id}, status_code=202)

    @app.post("/generations/{identifier}/answers")
    async def answer(identifier: str, incoming: Request) -> dict[str, str]:
        job = runtime.jobs.get(identifier)
        header = incoming.headers.get("authorization", "")
        token = header.removeprefix("Bearer ")
        if (
            not header.startswith("Bearer ")
            or job is None
            or not hmac.compare_digest(job[0], token)
        ):
            raise HTTPException(404, "Generation unavailable")
        body = bytearray()
        try:
            async with asyncio.timeout(15):
                async for part in incoming.stream():
                    if len(body) + len(part) > 65536:
                        raise HTTPException(413, "Answer exceeds limit")
                    body.extend(part)
        except TimeoutError:
            raise HTTPException(408, "Answer timed out") from None
        try:
            submission = AnswerSubmission.model_validate_json(body)
            runtime.interactions.answer(identifier, token, submission)
        except ValidationError:
            raise HTTPException(422, "Answer rejected") from None
        except InteractionFailure as error:
            status = {"unavailable": 404, "invalid": 422, "conflict": 409}.get(
                error.code, 422
            )
            raise HTTPException(status, "Answer rejected") from None
        return {"status": "accepted"}

    @app.post("/generations/{identifier}/cancel")
    async def cancel(identifier: str, incoming: Request) -> dict[str, str]:
        job = runtime.jobs.get(identifier)
        token = incoming.headers.get("authorization", "").removeprefix(
            "Bearer "
        )
        if job is None or not hmac.compare_digest(job[0], token):
            raise HTTPException(404, "Generation unavailable")
        _, task = job
        _request_stop(task)
        # A disconnected HTTP waiter must leave the generation cleanup running.
        await asyncio.wait((task,))
        return {"status": "cancelled"}
