"""Resolve one resource projection through the private execution service."""

from __future__ import annotations

import asyncio
import json
import os
import re
from pathlib import Path
from uuid import uuid4

from galadril_execution_adapter.wire import (
    Ack,
    Destroy,
    Execute,
    Load,
    Operation,
    Outcome,
    Request,
    Resources,
    Response,
    Result,
    Start,
)
from galadril_ontology import GolUnavailable
from galadril_ontology.effect_deadline import (
    EFFECT_DEADLINE_HEADER,
    EFFECT_REQUEST_HEADER,
    effect_request_timeout,
)
from pydantic import JsonValue, TypeAdapter, ValidationError

from galadril_scribe.plugin_retrieval import (
    ResourceCapability,
    ResourceProjection,
    RuntimeReply,
)

_PROFILE = "resource-resolver"
_ENTRYPOINT = "resolve"
_REQUEST_BYTES = 24 * 1024
_REPLY_BYTES = 16 * 1024
_RESOURCES = Resources(
    cpu_millis=1000, memory_bytes=256 * 1024 * 1024, gpu_millis=0, vram_bytes=0
)
_DIGEST = re.compile(r"[0-9a-f]{64}", re.ASCII)
_REQUEST_ID = re.compile(r"[0-9a-f]{32}", re.ASCII)
_JSON_OBJECT = TypeAdapter(dict[str, JsonValue])


class IsolatedResourceResolver:
    """Run a bounded four-frame transcript against a fresh remote generation.

    The local permit bounds client processes. Only the authenticated execution
    receipt confirms remote termination. The service owns the worker quota
    independently of a disconnected or cancelled Scribe caller.
    """

    def __init__(
        self,
        *,
        permit: Path,
        tenant: str,
        capability: ResourceCapability,
        publication_sha256: str,
        approved_artifact_sha256: str,
        slots: asyncio.Semaphore,
    ) -> None:
        """Bind a published capability to an independently approved workload."""
        if (
            permit != Path("/run/credentials/permit.json")
            or not tenant
            or capability.artifact_sha256 != approved_artifact_sha256
            or _DIGEST.fullmatch(publication_sha256) is None
        ):
            raise ValueError("Invalid isolated resource workload")
        self._permit = permit
        self._tenant = tenant
        self._identity = capability
        self._publication_sha256 = publication_sha256
        self._slots = slots

    @property
    def identity(self) -> ResourceCapability:
        """Identify the artifact that the trusted launcher will verify."""
        return self._identity

    async def resolve(
        self, payload: bytes, headers: dict[str, str]
    ) -> RuntimeReply:
        """Confirm the GOL effect only after a verified receipt and client exit."""
        request_id = headers.get(EFFECT_REQUEST_HEADER)
        timeout = effect_request_timeout(headers.get(EFFECT_DEADLINE_HEADER))
        if (
            headers.get("x-galadril-execution-tenant") != self._tenant
            or request_id is None
            or _REQUEST_ID.fullmatch(request_id) is None
            or timeout is None
            or len(payload) > _REQUEST_BYTES
        ):
            raise GolUnavailable("Resource workload invocation unavailable")

        try:
            data = ResourceProjection.model_validate_json(payload)
            async with asyncio.timeout(timeout):
                proposal = await self._execute(data)
        except (OSError, ValueError, RecursionError):
            raise GolUnavailable(
                "Resource workload execution unavailable"
            ) from None
        return RuntimeReply(
            payload=_JSON_OBJECT.dump_json(proposal),
            completed_request_ids=(request_id,),
        )

    async def _spawn(self) -> asyncio.subprocess.Process:
        """Launch only the packaged Rust RPC client with a closed environment."""
        metadata = {
            "service": "scribe",
            "tenant": self._tenant,
            "artifact": list(bytes.fromhex(self._identity.artifact_sha256)),
            "authorization": list(bytes.fromhex(self._publication_sha256)),
            "cpu_millis": _RESOURCES.cpu_millis,
            "memory_bytes": _RESOURCES.memory_bytes,
        }
        return await asyncio.create_subprocess_exec(
            "/execution-client",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            env={
                "GALADRIL_EXECUTION_ENDPOINT": os.environ.get(
                    "GALADRIL_EXECUTION_ENDPOINT", ""
                ),
                "GALADRIL_EXECUTION_PERMIT": str(self._permit),
                "GALADRIL_EXECUTION_METADATA": json.dumps(metadata),
            },
            limit=_REPLY_BYTES,
        )

    async def _execute(self, data: ResourceProjection) -> dict[str, JsonValue]:
        await self._slots.acquire()
        try:
            process, cancelled = await _owned_outcome(
                asyncio.create_task(self._spawn())
            )
        except (FileNotFoundError, PermissionError):
            self._slots.release()
            raise
        try:
            if cancelled:
                raise asyncio.CancelledError
            stdin = process.stdin
            stdout = process.stdout
            if stdin is None or stdout is None:
                raise GolUnavailable("Resource workload transport unavailable")
            worker = str(uuid4())
            commands = (
                Start(
                    type="start",
                    worker=worker,
                    profile=_PROFILE,
                    resources=_RESOURCES,
                ),
                Load(type="load", worker=worker, model="no-model"),
                Execute(
                    type="execute",
                    worker=worker,
                    entrypoint=_ENTRYPOINT,
                    input={
                        "plugin_binding": {
                            "capability_id": self._identity.capability_id,
                            "capability_version": self._identity.capability_version,
                            "publication_sha256": self._publication_sha256,
                            "artifact_sha256": self._identity.artifact_sha256,
                        },
                        "data": {
                            "query": data.query,
                            "aliases": list(data.aliases),
                        },
                        "parameters": {},
                    },
                ),
                Destroy(type="destroy", worker=worker),
            )
            for request_id, command in enumerate(commands, start=1):
                stdin.write(_encode(command, request_id))
            await stdin.drain()
            stdin.close()
            proposal: dict[str, JsonValue] | None = None
            for request_id, command in enumerate(commands, start=1):
                result = await _receive(stdout, request_id)
                if isinstance(command, Execute):
                    proposal = _proposal(result)
                elif not isinstance(result, Ack):
                    raise GolUnavailable("Resource workload lifecycle rejected")

            if (
                await stdout.read(1)
                or await process.wait() != 0
                or proposal is None
            ):
                raise GolUnavailable(
                    "Resource workload termination unavailable"
                )
            return proposal
        finally:
            _, interrupted = await _owned_outcome(
                asyncio.create_task(_terminate(process))
            )
            # A failed or timed out reap leaves this permit quarantined.
            self._slots.release()
            if interrupted:
                raise asyncio.CancelledError


def _encode(operation: Operation, request_id: int) -> bytes:
    """Encode exactly one bounded frame for the immutable request."""
    frame = (
        Request(version=1, id=request_id, operation=operation)
        .model_dump_json()
        .encode()
    )
    if len(frame) > _REQUEST_BYTES:
        raise GolUnavailable("Resource workload request exceeds limit")
    return frame + b"\n"


async def _receive(stdout: asyncio.StreamReader, request_id: int) -> Outcome:
    """Check correlation and reject incomplete output before interpreting it."""
    response = await stdout.readline()
    if not response.endswith(b"\n"):
        raise GolUnavailable("Resource workload response is incomplete")
    try:
        result = Response.model_validate_json(response)
    except ValidationError:
        raise GolUnavailable("Resource workload response is invalid") from None
    if result.id != request_id:
        raise GolUnavailable("Resource workload response is uncorrelated")
    return result.outcome


def _proposal(response: Outcome) -> dict[str, JsonValue]:
    if (
        isinstance(response, Result)
        and response.output.keys() == {"type", "output"}
        and response.output["type"] == "completed"
        and isinstance(output := response.output["output"], dict)
        and output.keys() == {"proposal"}
        and isinstance(proposal := output["proposal"], dict)
    ):
        return proposal
    raise GolUnavailable("Resource workload proposal is invalid")


async def _terminate(process: asyncio.subprocess.Process) -> None:
    """Reap the local client on every path including repeated cancellation."""
    if process.stdin is not None:
        process.stdin.close()
    if process.returncode is None:
        try:
            process.kill()
        except ProcessLookupError:
            pass
    async with asyncio.timeout(5):
        if process.stdout is not None:
            while await process.stdout.read(_REPLY_BYTES):
                pass
        status = await process.wait()
        if process.returncode != status:
            raise GolUnavailable("Resource workload exit is unconfirmed")


async def _owned_outcome[T](task: asyncio.Task[T]) -> tuple[T, bool]:
    """Keep the launch/reap task owned while cancellation is pending."""
    cancelled = False
    while not task.done():
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            cancelled = True
    return task.result(), cancelled
