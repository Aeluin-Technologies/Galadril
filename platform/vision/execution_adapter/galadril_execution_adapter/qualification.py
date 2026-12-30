"""One private qualification call over an independently isolated guest's pipes.

The deployment supervisor owns image verification, physical reservation, guest
lifetime and cleanup. This adapter cannot select or launch an executable, use
a network endpoint, authorize production work or publish any result.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from dataclasses import dataclass
from typing import Annotated, Literal, Protocol

from galadril_proposal_worker import ProposalBinding
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    TypeAdapter,
    model_validator,
)

from galadril_execution_adapter.wire import (
    DEFAULT_FRAME_BYTES,
    Ack,
    Destroy,
    Execute,
    Identifier,
    Load,
    Request,
    Resources,
    Response,
    Result,
    Start,
    decode_json,
)

_DATA = TypeAdapter(JsonValue)


class QualificationDenied(Exception):
    """No proposal may be used. The supervisor must still confirm guest exit."""


class _Record(BaseModel):
    model_config = ConfigDict(
        extra="forbid", frozen=True, strict=True, hide_input_in_errors=True
    )


type ArtifactFormat = Literal["arrow_ipc", "parquet", "float64_le"]
type ByteCount = Annotated[int, Field(gt=0, le=64 * 1024**3)]


class OutputLimit(_Record):
    """Output role, format and byte quota fixed before reserving a worker."""

    role: Literal["result", "checkpoint"]
    format: ArtifactFormat
    max_bytes: ByteCount


class Artifact(_Record):
    """One authorized immutable snapshot. The host checks its GOL schema."""

    role: Literal["input", "checkpoint", "result"]
    format: ArtifactFormat
    size: ByteCount
    sha256: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]

    @model_validator(mode="after")
    def aligned(self) -> Artifact:
        """Reject truncated binary64 arrays before any data access."""
        if self.format == "float64_le" and self.size % 8:
            raise ValueError("Invalid binary64 length")
        return self


class Scope(_Record):
    """Trusted one-generation reservation with an absolute event-loop deadline."""

    generation: Identifier
    tenant: Annotated[str, Field(pattern=r"^[a-zA-Z0-9_-]{1,64}$")]
    profile: Identifier
    entrypoint: Identifier
    binding: ProposalBinding
    resources: Resources
    input_sha256: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
    artifact: Artifact | None = None
    output: OutputLimit | None = None
    deadline: Annotated[float, Field(gt=0, allow_inf_nan=False)]


class Authority(Protocol):
    """Independent host decisions. A guest response grants no permission."""

    async def admit(self, scope: Scope, data: bytes) -> bool:
        """Check reservation, live scope, approved projection and exact input."""
        ...

    async def release(self, scope: Scope, proposal: bytes) -> bool:
        """Recheck live scope, proposal projection and confirmed physical exit."""
        ...


class PrivateSink(Protocol):
    """Exclusive bounded output channel to an already provisioned guest."""

    def write(self, data: bytes, /) -> None:
        """Queue a bounded frame."""
        ...

    async def drain(self) -> None:
        """Wait for backpressure."""
        ...

    def close(self) -> None:
        """Close the write side, including on failure."""
        ...


class AuthorizedSnapshot(Protocol):
    """Tenant-scoped immutable artifact access. References are never grants."""

    async def read(self, scope: Scope, offset: int, size: int) -> bytes:
        """Check live read permission on the pinned snapshot for every range."""
        ...


_BLOCK = 1024 * 1024


@dataclass(frozen=True, slots=True)
class ArtifactChannel:
    """One separately provisioned binary pipe for a dataset or resume state."""

    source: AuthorizedSnapshot
    sink: PrivateSink

    async def _read(self, scope: Scope, offset: int, size: int) -> bytes:
        await asyncio.sleep(0)
        chunk = await self.source.read(scope, offset, size)
        if (
            type(chunk) is not bytes
            or len(chunk) != size
            or asyncio.get_running_loop().time() >= scope.deadline
        ):
            raise QualificationDenied
        return chunk

    async def transfer(self, scope: Scope) -> None:
        """Verify all bytes before disclosure, then recheck each transmitted block.

        At most 65,536 fixed-size hashes are retained. The source checks
        authorization again on the second pass, including after backpressure.
        """
        artifact = scope.artifact
        if artifact is None:
            raise QualificationDenied
        digest = hashlib.sha256()
        blocks: list[bytes] = []
        for offset in range(0, artifact.size, _BLOCK):
            chunk = await self._read(
                scope, offset, min(_BLOCK, artifact.size - offset)
            )
            digest.update(chunk)
            blocks.append(hashlib.sha256(chunk).digest())
        if digest.hexdigest() != artifact.sha256:
            raise QualificationDenied

        for index, expected in enumerate(blocks):
            offset = index * _BLOCK
            chunk = await self._read(
                scope, offset, min(_BLOCK, artifact.size - offset)
            )
            if hashlib.sha256(chunk).digest() != expected:
                raise QualificationDenied
            self.sink.write(chunk)
            await self.sink.drain()


class Quarantine(Protocol):
    """Private, generation-fenced staging. Only the host can finalize a write."""

    async def stage(self, scope: Scope, offset: int, data: bytes) -> bool:
        """Check live permission and append exactly at the expected offset."""
        ...


@dataclass(frozen=True, slots=True)
class OutputChannel:
    """One bounded binary result or checkpoint from a dedicated guest pipe."""

    source: asyncio.StreamReader
    quarantine: Quarantine

    async def receive(
        self, scope: Scope, proposal: dict[str, JsonValue]
    ) -> None:
        """Stage exactly the advertised content privately, rejecting mismatches."""
        limit = scope.output
        artifact = Artifact.model_validate(proposal.get("artifact"))
        if (
            limit is None
            or limit.format != artifact.format
            or limit.role != artifact.role
            or limit.max_bytes < artifact.size
        ):
            raise QualificationDenied
        digest = hashlib.sha256()
        for offset in range(0, artifact.size, _BLOCK):
            await asyncio.sleep(0)
            chunk = await self.source.readexactly(
                min(_BLOCK, artifact.size - offset)
            )
            if (
                asyncio.get_running_loop().time() >= scope.deadline
                or await self.quarantine.stage(scope, offset, chunk) is not True
            ):
                raise QualificationDenied
            digest.update(chunk)
        if digest.hexdigest() != artifact.sha256 or await self.source.read(1):
            raise QualificationDenied


class _Output(_Record):
    proposal: dict[str, JsonValue]


class _Completed(_Record):
    type: Literal["completed"]
    output: _Output


def _encode(value: object) -> bytes:
    return json.dumps(
        value, ensure_ascii=False, allow_nan=False, separators=(",", ":")
    ).encode()


def _transcript(scope: Scope, data: bytes) -> list[bytes]:
    if (
        len(data) > DEFAULT_FRAME_BYTES
        or hashlib.sha256(data).hexdigest() != scope.input_sha256
        or scope.resources.gpu_millis
        or scope.resources.vram_bytes
    ):
        raise QualificationDenied
    payload = _DATA.validate_python(decode_json(data), strict=True)
    if (isinstance(payload, dict) and "artifact" in payload) != (
        scope.artifact is not None
    ):
        raise QualificationDenied
    if scope.artifact is not None and (
        scope.artifact.role == "result"
        or not isinstance(payload, dict)
        or Artifact.model_validate(payload.get("artifact")) != scope.artifact
    ):
        raise QualificationDenied
    worker = scope.generation
    binding = scope.binding
    operations = (
        Start(
            type="start",
            worker=worker,
            profile=scope.profile,
            resources=scope.resources,
        ),
        Load(type="load", worker=worker, model="no-model"),
        Execute(
            type="execute",
            worker=worker,
            entrypoint=scope.entrypoint,
            input={
                "plugin_binding": {
                    "capability_id": binding.capability_id,
                    "capability_version": binding.capability_version,
                    "publication_sha256": binding.publication_sha256,
                    "artifact_sha256": binding.artifact_sha256,
                },
                "data": payload,
                "parameters": {},
            },
        ),
        Destroy(type="destroy", worker=worker),
    )
    frames: list[bytes] = []
    for index, operation in enumerate(operations, 1):
        request = Request(version=1, id=index, operation=operation)
        frame = _encode(request.model_dump(mode="python"))
        if len(frame) > DEFAULT_FRAME_BYTES:
            raise QualificationDenied
        frames.append(frame + b"\n")
    return frames


class QualificationSession:
    """Consume one private guest generation. Never retry an uncertain call."""

    def __init__(
        self,
        scope: Scope,
        reader: asyncio.StreamReader,
        writer: PrivateSink,
        authority: Authority,
        *,
        artifact: ArtifactChannel | None = None,
        output: OutputChannel | None = None,
    ) -> None:
        self._output = output
        self._artifact = artifact
        self._scope = scope
        self._reader = reader
        self._writer = writer
        self._authority = authority
        self._used = False

    async def invoke(self, data: bytes) -> dict[str, JsonValue]:
        """Return a checked proposal or fail closed, preserving cancellation.

        The reader must be provisioned with a limit of at most 1 MiB. On
        timeout, cancellation or failure the host must retire the generation
        before releasing its reservation. Closing a pipe cannot attest exit.
        """
        if self._used:
            raise QualificationDenied
        self._used = True
        scope = self._scope
        try:
            async with asyncio.timeout_at(scope.deadline):
                try:
                    result = await self._exchange(data)
                finally:
                    try:
                        self._writer.close()
                    finally:
                        if self._artifact is not None:
                            self._artifact.sink.close()
                if await self._reader.read(1):
                    raise QualificationDenied
                encoded = await asyncio.to_thread(_encode, result)
                self._check_deadline()
                if await self._authority.release(scope, encoded) is not True:
                    raise QualificationDenied
                self._check_deadline()
                return result
        except Exception:
            raise QualificationDenied from None

    def _check_deadline(self) -> None:
        if asyncio.get_running_loop().time() >= self._scope.deadline:
            raise QualificationDenied

    async def _exchange(self, data: bytes) -> dict[str, JsonValue]:
        scope = self._scope
        if (self._artifact is None) != (scope.artifact is None) or (
            self._output is None
        ) != (scope.output is None):
            raise QualificationDenied
        frames = await asyncio.to_thread(_transcript, scope, data)
        proposal: dict[str, JsonValue] | None = None
        for expected, frame in enumerate(frames, 1):
            if (
                expected in (1, 3)
                and await self._authority.admit(scope, data) is not True
            ):
                raise QualificationDenied
            self._check_deadline()
            self._writer.write(frame)
            await self._writer.drain()
            if expected == 3 and self._artifact is not None:
                await self._artifact.transfer(scope)
            reply = await self._reader.readuntil(b"\n")
            if len(reply) > DEFAULT_FRAME_BYTES + 1:
                raise QualificationDenied
            response = await asyncio.to_thread(_parse, reply, expected)
            if response is not None:
                if ("artifact" in response) != (self._output is not None):
                    raise QualificationDenied
                if self._output is not None:
                    await self._output.receive(scope, response)
                proposal = response
        if proposal is None:
            raise QualificationDenied
        return proposal


def _parse(frame: bytes, expected: int) -> dict[str, JsonValue] | None:
    response = Response.model_validate(decode_json(frame))
    if response.id != expected:
        raise QualificationDenied
    if expected == 3 and isinstance(response.outcome, Result):
        return _Completed.model_validate(
            response.outcome.output
        ).output.proposal
    if expected == 3 or not isinstance(response.outcome, Ack):
        raise QualificationDenied
    return None
