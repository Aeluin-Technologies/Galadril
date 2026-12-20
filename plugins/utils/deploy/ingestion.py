"""Generate one mailbox-scoped pipeline source for operator review."""

from __future__ import annotations

import argparse
import re
from pathlib import Path

from galadril_pipeline.config import Source
from galadril_plugin_sdk import (
    IngestionContract,
    IngestionFormat,
    PluginManifest,
    SecondaryIngestion,
)

_PACKAGE = (
    Path(__file__).absolute().parent.parent / "src/galadril_plugins/utils"
)
_CAPABILITY = "utils.input.email"


def mailbox_source(account: str, consumer: str) -> Source:
    """Bind the primary message and its separate attachments to one mailbox."""
    if not re.fullmatch(r"[a-f0-9]{32}", account):
        raise ValueError("Expected the canonical mailbox identifier")
    manifest = PluginManifest.model_validate_json(
        (_PACKAGE / "plugin.json").read_bytes()
    )
    (package,) = (
        entry for entry in manifest.ontologies if _CAPABILITY in entry.contracts
    )
    (symbol,) = package.contracts[_CAPABILITY].targets
    prefix = (
        r"^[A-Za-z0-9_-]{1,64}/raw/email/[a-f0-9]{32}/"
        rf"email-{account}-[a-f0-9]{{32}}"
    )
    primary = IngestionContract(
        destination="mail-message",
        ontology_id=package.id,
        symbol_key=symbol,
        formats=(
            IngestionFormat(
                media_type="application/json", extensions=("json",)
            ),
        ),
        max_bytes=768 * 1024,
        effects=("store", "read"),
    )
    attachment = IngestionContract(
        destination="mail-attachment",
        ontology_id=package.id,
        symbol_key=symbol,
        formats=(
            IngestionFormat(media_type="text/plain", extensions=("txt",)),
            IngestionFormat(media_type="text/csv", extensions=("csv",)),
            IngestionFormat(media_type="application/pdf", extensions=("pdf",)),
            IngestionFormat(media_type="image/png", extensions=("png",)),
            IngestionFormat(
                media_type="image/jpeg", extensions=("jpg", "jpeg")
            ),
            IngestionFormat(media_type="image/webp", extensions=("webp",)),
        ),
        max_bytes=12 * 1024 * 1024,
        effects=("attach",),
    )
    return Source.model_validate(
        {
            "id": "mail",
            "topic": "raw",
            "group_id": "email",
            "account_id": account,
            "capability_id": _CAPABILITY,
            "capability_version": manifest.version,
            "source_kind": "email",
            "schema_path": "schemas/avro/email.avsc",
            "parser": "json",
            "content_types": ["application/json"],
            "match_pattern": prefix + r"[.]json$",
            "ingestion_block": consumer,
            "ingestion": primary,
            "secondary_ingestion": SecondaryIngestion(
                match_pattern=prefix
                + r"-attachment-(?:[0-9]|[12][0-9]|3[01])$",
                contract=attachment,
            ),
        }
    )


class _Options(argparse.Namespace):
    mailbox: str
    consumer: str


def main() -> None:
    """Print a source declaration without contacting any runtime."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mailbox", required=True)
    parser.add_argument("--consumer", required=True)
    options = parser.parse_args(namespace=_Options())
    try:
        source = mailbox_source(options.mailbox, options.consumer)
    except ValueError:
        parser.error("Invalid mailbox, consumer or plugin descriptor")
    print(source.model_dump_json(indent=2, exclude_none=True))


if __name__ == "__main__":
    main()
