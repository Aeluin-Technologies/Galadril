"""Use the approved Linux launcher and execution protocol for resource proposals."""

from __future__ import annotations

import asyncio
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
    """A pinned stdio process that produces data proposals under host supervision.

    Deploy Scribe as an unprivileged user in a private PID namespace or with
    trusted same-UID peers. The operator owns the launcher and immutable layout.
    The launcher checks its exact parent, verifies and seals the OCI executable,
    strips environment and file descriptors, and enforces Linux isolation.
    A successful stdio frame carries no authority to claim process termination.
    """

    def __init__(
        self,
        *,
        launcher: Path,
        layout: Path,
        capability: ResourceCapability,
        publication_sha256: str,
        approved_artifact_sha256: str,
        slots: asyncio.Semaphore,
    ) -> None:
        """Bind a published capability to an independently approved workload."""
        if (
            not launcher.is_absolute()
            or not layout.is_absolute()
            or capability.artifact_sha256 != approved_artifact_sha256
            or _DIGEST.fullmatch(publication_sha256) is None
        ):
            raise ValueError("Invalid isolated resource workload")
        self._launcher = launcher
        self._layout = layout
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
        """Release capacity and issue terminal evidence after reaping the child."""
        request_id = headers.get(EFFECT_REQUEST_HEADER)
        timeout = effect_request_timeout(headers.get(EFFECT_DEADLINE_HEADER))
        if (
            request_id is None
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
        return await asyncio.create_subprocess_exec(
            self._launcher,
            "--layout",
            self._layout,
            "--artifact-sha256",
            self._identity.artifact_sha256,
            "--parent-pid",
            str(os.getpid()),
            "--",
            "--profile",
            _PROFILE,
            "--entrypoint",
            _ENTRYPOINT,
            "--capability-id",
            self._identity.capability_id,
            "--capability-version",
            self._identity.capability_version,
            "--publication-sha256",
            self._publication_sha256,
            "--artifact-sha256",
            self._identity.artifact_sha256,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            env={},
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
            proposal: dict[str, JsonValue] | None = None
            for request_id, command in enumerate(commands, start=1):
                result = await _exchange(stdin, stdout, command, request_id)
                if isinstance(command, Execute):
                    proposal = _proposal(result)
                elif not isinstance(result, Ack):
                    raise GolUnavailable("Resource workload lifecycle rejected")

            stdin.close()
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


async def _exchange(
    stdin: asyncio.StreamWriter,
    stdout: asyncio.StreamReader,
    operation: Operation,
    request_id: int,
) -> Outcome:
    frame = (
        Request(version=1, id=request_id, operation=operation)
        .model_dump_json()
        .encode()
    )
    if len(frame) > _REQUEST_BYTES:
        raise GolUnavailable("Resource workload request exceeds limit")
    stdin.write(frame + b"\n")
    await stdin.drain()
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
