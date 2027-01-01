"""Project supplied documents before protected specialists receive them."""

import asyncio
import base64
import hashlib
import json
import os
import re

import httpx
from galadril_model_client import ModelClient
from galadril_pipeline.model_contracts import PrivateTarget
from pydantic import BaseModel

from galadril_scribe.contracts import Attachment, ProjectedPdf, RunRequest
from galadril_scribe.media import StorageMedia
from galadril_scribe.model_gateway import model_identity
from galadril_scribe.redaction import (
    PRIVATE_MODEL_ASSETS,
    RedactionFailure,
    RedactionRuntime,
    private_model_directory,
    private_mount,
)
from galadril_scribe.redaction_contracts import (
    MAX_DOCUMENT_BYTES,
    PrivateBatch,
    PrivateBatchItem,
)

_SNAPSHOT_ROOT = "/var/lib/galadril/model-snapshots"


class _VerifiedProjection(BaseModel):
    """No original text, inference result or digest of a document leaves Scribe."""

    verified: bool = True


def _snapshot(target: PrivateTarget) -> str:
    """Check all bytes on the read-only, administrator-owned mount."""
    digest = target.artifact.weights
    if not re.fullmatch(r"[a-f0-9]{64}", digest):
        raise ValueError("Invalid preprocessing identity")
    if os.environ.get("GALADRIL_MODEL_ARTIFACT_ROOT") != _SNAPSHOT_ROOT:
        raise ValueError("Invalid preprocessing mount")
    root = private_mount(_SNAPSHOT_ROOT)
    platform = private_mount(str(root / "platform"))
    # Select an installed directory by identity. No remote field is ever
    # interpreted as a filesystem path, including during canonicalization.
    with os.scandir(platform) as entries:
        installed = next(
            (
                entry
                for entry in entries
                if entry.name == digest and entry.is_dir(follow_symlinks=False)
            ),
            None,
        )
    if installed is None:
        raise ValueError("Preprocessing snapshot unavailable")
    directory = private_model_directory(installed.path)
    if directory.parent != platform or {
        entry.name for entry in directory.iterdir()
    } != set(PRIVATE_MODEL_ASSETS):
        raise ValueError("Invalid preprocessing assets")
    files: dict[str, str] = {}
    for name in PRIVATE_MODEL_ASSETS:
        with (directory / name).open("rb") as source:
            files[name] = hashlib.file_digest(source, "sha256").hexdigest()
    manifest = json.dumps(files, sort_keys=True, separators=(",", ":")).encode()
    if (
        hashlib.sha256(manifest).hexdigest() != target.artifact.weights
        or files["spm.model"] != target.artifact.tokenizer
        or hashlib.sha256(target.runtime.encode()).hexdigest()
        != target.artifact.preprocessing
    ):
        raise ValueError("Private preprocessing identity mismatch")
    return str(directory)


class PrivateContextProcessor:
    __slots__ = ("model_dir", "runtime", "broker", "gate")

    def __init__(
        self,
        model_dir: str,
        *,
        broker: ModelClient | None = None,
        workers: int = 1,
    ) -> None:
        self.broker = broker
        self.model_dir = model_dir
        self.runtime = RedactionRuntime(private_workers=workers)
        self.gate = asyncio.BoundedSemaphore(workers)

    def available(self) -> bool:
        if self.broker is not None:
            return (
                os.environ.get("GALADRIL_MODEL_ARTIFACT_ROOT") == _SNAPSHOT_ROOT
            )
        try:
            private_model_directory(self.model_dir)
        except (OSError, ValueError):
            return False
        return True

    async def project_sources(self, sources: PrivateBatch) -> tuple[str, ...]:
        if self.broker is None:
            values = await self.runtime.run_private(sources, self.model_dir)
        else:
            if self.gate.locked():
                raise RedactionFailure("Private projection capacity exceeded")
            async with self.gate:
                plan = await self.broker.resolve(
                    model_identity(), "scientific", "document.privacy"
                )
                if not isinstance(plan.target, PrivateTarget):
                    raise ValueError("Private preprocessing binding required")
                try:
                    directory = await asyncio.to_thread(_snapshot, plan.target)
                except OSError:
                    raise ValueError(
                        "Private preprocessing unavailable"
                    ) from None
                values = await self.runtime.run_private(sources, directory)
                if len(values) != len(sources):
                    raise ValueError("Private projection incomplete")
                receipt = await self.broker.invoke(plan, _VerifiedProjection())
                if (
                    len(receipt.output) != 1
                    or receipt.output.get("confirmed") is not True
                ):
                    raise ValueError("Private projection release refused")
        if len(values) != len(sources):
            raise RedactionFailure("Private projection incomplete")
        return values

    async def project_document(
        self, mime: str, content: bytes, encoded: str
    ) -> str:
        if not self.available():
            raise ValueError("Required privacy preprocessing is unavailable")
        source: PrivateBatchItem
        if mime == "application/pdf" and len(content) <= MAX_DOCUMENT_BYTES:
            source = ("pdf", encoded)
        elif mime in {"text/plain", "text/csv"} and len(content) <= 65536:
            source = ("text", content.decode("utf-8-sig", errors="strict"))
        else:
            raise RedactionFailure("Unsupported private document")
        values = await self.project_sources((source,))
        if not values[0].strip():
            raise RedactionFailure("Private projection incomplete")
        return values[0]

    async def prepare(
        self, request: RunRequest, client: httpx.AsyncClient
    ) -> RunRequest:
        sources: list[PrivateBatchItem] = []
        media = StorageMedia(client)
        media.remaining = MAX_DOCUMENT_BYTES
        positions: dict[str, int] = {}

        async def attachment(value: Attachment) -> int:
            if value.kind == "text":
                sources.append(("text", value.text))
                return len(sources) - 1
            if (
                value.kind != "document"
                or value.media_type != "application/pdf"
                or not value.trusted_storage
            ):
                raise RedactionFailure("Unsupported private attachment")
            # Repeated history entries can bind the same URL to a different
            # identity. Verify each reference before sharing its projection.
            document = await media.download(value)
            if value.url not in positions:
                sources.append(
                    ("pdf", base64.b64encode(document.data).decode())
                )
                positions[value.url] = len(sources) - 1
            return positions[value.url]

        attached = [await attachment(value) for value in request.attachments]
        history = [
            [await attachment(value) for value in message.attachments]
            for message in request.history
        ]
        values = await self.project_sources(tuple(sources))

        def projected(
            indices: list[int], originals: list[Attachment]
        ) -> list[Attachment]:
            return [
                ProjectedPdf(
                    kind="text",
                    text=values[index].replace("\f", "\n"),
                    file_id=original.file_id,
                    sha256=original.sha256,
                )
                if original.kind == "document"
                else Attachment(
                    kind="text",
                    text=values[index].replace("\f", "\n"),
                    file_id=original.file_id,
                )
                for index, original in zip(indices, originals, strict=True)
            ]

        return request.model_copy(
            update={
                "attachments": projected(attached, request.attachments),
                "history": [
                    message.model_copy(
                        update={
                            "attachments": projected(
                                indices, message.attachments
                            )
                        }
                    )
                    for message, indices in zip(
                        request.history, history, strict=True
                    )
                ],
            }
        )
