"""Declare a logical input and optionally exercise an approved deployment."""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path
from uuid import UUID

import httpx
from galadril_pipeline.config import Source
from galadril_plugin_runtime.ingestion import (
    IngestionClient,
    IngestionError,
    IngestionRoute,
    IngestionSettings,
)
from galadril_plugin_sdk import (
    IngestionContract,
    IngestionFormat,
    IngestionRequirement,
    ModelRequirement,
)


def notes() -> tuple[IngestionRequirement, Source]:
    """Pair a manifest requirement with the source of a published pipeline."""
    need = IngestionRequirement(
        slot="source", pipeline_id="research", source_id="notes"
    )
    contract = IngestionContract(
        destination="research-notes",
        ontology_id="example.notes",
        symbol_key="example.notes::Note",
        max_bytes=65536,
        formats=(
            IngestionFormat(media_type="text/plain", extensions=("txt",)),
        ),
        metadata=("filename", "size", "media_type", "sha256", "title"),
        effects=("store", "read"),
        model_requirements=(
            ModelRequirement(slot="notes.describe", capability="generation"),
        ),
    )
    return need, Source(
        id=need.source_id,
        group_id="research",
        topic="notes.raw",
        parser="text",
        match_pattern=r"^[A-Za-z0-9_-]+/raw/research/[a-f0-9]{32}/[^/]+[.]txt$",
        schema_path="schemas/avro/text.avsc",
        content_types=("text/plain",),
        ingestion_block="describe",
        ingestion=contract,
    )


async def deliver(need: IngestionRequirement, source: Source) -> None:
    """Send only a fixed synthetic note using a user-authorized release."""
    origin = os.environ["GALADRIL_STUDIO_ORIGIN"]
    if (
        not origin.startswith("https://")
        or not source.group_id
        or not source.ingestion
    ):
        raise ValueError("An HTTPS deployment with a bound source is required")
    settings = IngestionSettings(
        gateway_url=f"{origin}/graphql",
        storage_origins=(origin,),
        tenant_id=os.environ["GALADRIL_TENANT"],
        subject=os.environ["GALADRIL_SUBJECT"],
        group_id=source.group_id,
        route=IngestionRoute(
            pipeline_id=need.pipeline_id,
            source_id=need.source_id,
            revision_id=os.environ["GALADRIL_PUBLISHED_REVISION"],
        ),
        max_bytes=source.ingestion.max_bytes,
    )
    path = Path(os.environ["GALADRIL_SESSION_FILE"])

    async def credential() -> str:
        return (
            await asyncio.to_thread(path.read_text, encoding="utf-8")
        ).strip()

    async with httpx.AsyncClient(trust_env=False) as http:
        await IngestionClient(settings, http, credential).upload(
            b"Synthetic observation for the research pipeline.\n",
            name="note.txt",
            content_type="text/plain",
            request_id=UUID(os.environ["GALADRIL_REQUEST_ID"]),
            metadata={"title": "Synthetic observation"},
        )
    print("Admitted. Processing is asynchronous.")


def main() -> None:
    """Run offline validation unless explicitly invoked with --deliver."""
    need, source = notes()
    payload = source.model_dump_json(exclude_none=True)
    if Source.model_validate_json(payload) != source:
        raise AssertionError(
            "Ingestion declaration changed during serialization"
        )
    if len(sys.argv) == 1:
        print(need.model_dump_json())
        print(payload)
    elif sys.argv[1:] == ["--deliver"]:
        try:
            asyncio.run(deliver(need, source))
        except (IngestionError, OSError, KeyError, ValueError):
            raise SystemExit(
                "Delivery unavailable. Verify publication and permissions."
            ) from None
    else:
        raise SystemExit("Expected no arguments or --deliver")


if __name__ == "__main__":
    main()
