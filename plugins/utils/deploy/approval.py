"""Prepare the operator approval for the independently built Utils release."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import BinaryIO

from galadril_plugin_sdk import MarketplaceDescriptor, PluginManifest
from galadril_plugin_sdk.approval import merge_approval
from pydantic import JsonValue, TypeAdapter, ValidationError

_DEPLOY = Path(__file__).absolute().parent
_PACKAGE = _DEPLOY.parent / "src/galadril_plugins/utils"
_HOST_SCHEMAS = _DEPLOY.parents[2] / "schemas/avro"
_CAPABILITY = "utils.input.email"
_RECORD = TypeAdapter(dict[str, JsonValue])
_MAX_CATALOG_BYTES = 256 * 1024


def _read_record(source: BinaryIO) -> dict[str, JsonValue]:
    contents = source.read(_MAX_CATALOG_BYTES + 1)
    if len(contents) > _MAX_CATALOG_BYTES:
        raise ValueError("Approval input exceeds size limit")
    return _RECORD.validate_json(contents)


def _publication_schema() -> str:
    """Inline the host envelope dependencies in the pinned Avro document."""
    with (_PACKAGE / "email.avsc").open("rb") as source:
        email = _read_record(source)
    dependencies = {
        "authz": ("com.galadril.auth.Authz", "authz.avsc"),
        "observation": (
            "com.galadril.observation.ObservationContext",
            "observation_context.avsc",
        ),
    }
    fields = email.get("fields")
    if not isinstance(fields, list):
        raise ValueError("Email schema is missing its record fields")
    for field in fields:
        if not isinstance(field, dict):
            raise ValueError("Invalid email schema field")
        name = field.get("name")
        if not isinstance(name, str) or name not in dependencies:
            continue
        reference, filename = dependencies.pop(name)
        if field.get("type") != ["null", reference]:
            raise ValueError("Email schema host dependency changed")
        with (_HOST_SCHEMAS / filename).open("rb") as source:
            dependency = _read_record(source)
        if (
            reference
            != f"{dependency.get('namespace')}.{dependency.get('name')}"
        ):
            raise ValueError("Email schema host dependency has a new identity")
        field["type"] = ["null", dependency]
    if dependencies:
        raise ValueError("Email schema is missing the host envelope")
    return json.dumps(email, separators=(",", ":"), ensure_ascii=False)


def _proposal_releases(
    manifest: PluginManifest, digest: str
) -> list[dict[str, JsonValue]]:
    """Bind the reviewed worker solely to the two minimized projections."""
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
        raise ValueError("Expected the reviewed proposal OCI manifest digest")
    result: list[dict[str, JsonValue]] = []
    for kind in ("message", "attachment"):
        key = f"{kind}_observation"
        identifier = f"utils.algorithm.{key}"
        binding = manifest.bindings.get(identifier)
        if binding is None or binding.proposal is None:
            raise ValueError("Missing Utils proposal binding")
        result.append(
            {
                "capability_id": identifier,
                "capability_version": manifest.version,
                "capability_binding": {
                    "artifact_sha256": digest.removeprefix("sha256:"),
                    "projection_version": 1,
                    "input_path": f"record.raw_payload.metadata.{kind}_projection_v1",
                    "output_key": key,
                },
            }
        )
    return result


def approval(
    image_digest: str,
    existing_catalog: BinaryIO | None,
    proposal_image_digest: str | None = None,
) -> str:
    """Prepare an immutable approval for operator review without activating it."""
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", image_digest):
        raise ValueError("Expected the reviewed collector OCI manifest digest")
    manifest = PluginManifest.model_validate_json(
        (_PACKAGE / "plugin.json").read_bytes()
    )
    frontend = manifest.frontend.get(_CAPABILITY)
    if frontend is None:
        raise ValueError("Mail capability has no frontend contribution")
    marketplace = MarketplaceDescriptor.model_validate(
        {
            "name": "Utils",
            "description": (
                "Connect mailboxes and collect incoming messages and attachments "
                "for authorized Galadril pipelines."
            ),
            "publisher": "Aeluin Technologies",
            "origin": "official",
            "icon": "connection",
            "category": "Communications",
            "compatibility": f"Utils {manifest.version} with communication.mail 1.2.0",
            "features": [
                "Mailbox configuration and connection validation",
                "OAuth when configured by the operator",
                "Mailbox access settings and credential rotation",
                "Read-only IMAP collection",
                "Authorized messages, conversations and attachment records",
                "Review of observations and delivery events",
            ],
            "requirements": [
                "Operator-configured mailbox worker",
                "Published communication.mail package and workspace grants",
                "Vault keyring and destination grants for managed credentials",
            ],
            "permissions": [
                "Configure mailboxes and collect authorized messages",
                "Read and update individually authorized communication records",
                "Use account credentials only through approved connectors",
            ],
            "installation": {
                "version": 1,
                "inputs": [
                    {
                        "id": "deployment_name",
                        "label": "Installation name",
                        "type": "text",
                        "required": False,
                    }
                ],
                "dependencies": [],
                "outputs": [
                    "Messages with separately authorized attachments",
                    "Mailbox occurrences, correspondents and conversations",
                    "Observations and delivery events",
                ],
            },
            "dataCategories": [
                "Mailbox credentials",
                "Message contents and metadata",
                "Attachments",
            ],
            "destinations": [
                "Configured mail provider",
                "Galadril tenant ingestion",
            ],
            "configurationRequired": True,
        }
    )
    release: dict[str, JsonValue] = {
        "capability_id": _CAPABILITY,
        "capability_version": manifest.version,
        "source_binding": {
            "artifact_sha256": image_digest.removeprefix("sha256:"),
            "schema_path": "schemas/avro/email.avsc",
            "parser": "json",
            "source_kind": "email",
            "avro_json": _publication_schema(),
        },
        "frontend": _RECORD.validate_json(
            frontend.model_dump_json(
                by_alias=True, exclude_none=True, exclude_defaults=True
            )
        ),
        "marketplace": _RECORD.validate_json(
            marketplace.model_dump_json(
                by_alias=True, exclude_none=True, exclude_defaults=True
            )
        ),
    }
    catalog = _read_record(existing_catalog) if existing_catalog else {}
    merge_approval(catalog, release)
    if proposal_image_digest is not None:
        for proposal in _proposal_releases(manifest, proposal_image_digest):
            merge_approval(catalog, proposal)
    output = json.dumps(catalog, indent=2, ensure_ascii=False) + "\n"
    if len(output.encode()) > _MAX_CATALOG_BYTES:
        raise ValueError("Approval catalog exceeds Registry size limit")
    return output


class _Command(argparse.Namespace):
    image_digest: str
    proposal_image_digest: str | None
    existing_catalog: bool


def main() -> None:
    """Render the approval as JSON for operator review."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image-digest", required=True)
    parser.add_argument(
        "--proposal-image-digest",
        help="Also approve the independently reviewed proposal image",
    )
    parser.add_argument(
        "--existing-catalog",
        action="store_true",
        help="Read the existing catalogue from standard input",
    )
    args = parser.parse_args(namespace=_Command())
    try:
        output = approval(
            args.image_digest,
            sys.stdin.buffer if args.existing_catalog else None,
            args.proposal_image_digest,
        )
    except ValidationError:
        parser.exit(1, "The release manifest or catalog did not validate\n")
    except OSError:
        parser.exit(1, "A release input could not be read\n")
    except ValueError as error:
        parser.exit(1, f"{error}\n")
    print(output, end="")


if __name__ == "__main__":
    main()
