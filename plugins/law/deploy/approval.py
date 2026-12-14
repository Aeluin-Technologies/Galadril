"""Prepare the standalone Law application for operator approval."""

import argparse
import json
import re
import sys
from pathlib import Path
from typing import BinaryIO

from galadril_plugin_sdk import MarketplaceDescriptor, PluginManifest
from galadril_plugin_sdk.approval import bind_ontology, merge_approval
from pydantic import JsonValue, TypeAdapter

_PACKAGE = Path(__file__).absolute().parents[1] / "src/galadril_plugins/law"
_CAPABILITY = "law.algorithm.open_case"
_RECORD = TypeAdapter(dict[str, JsonValue])
_MAX_BYTES = 256 * 1024


def approval(image_digest: str, existing: BinaryIO | None) -> str:
    """Merge a pinned worker and Studio descriptor without activating them."""
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", image_digest):
        raise ValueError("Invalid image digest")
    manifest = PluginManifest.model_validate_json(
        (_PACKAGE / "plugin.json").read_bytes()
    )
    listing = MarketplaceDescriptor.model_validate_json(
        (_PACKAGE / "marketplace.json").read_bytes()
    )
    descriptor = manifest.frontend.get(_CAPABILITY)
    binding = manifest.bindings.get(_CAPABILITY)
    if (
        not descriptor
        or not descriptor.business_context
        or not binding
        or not binding.proposal
    ):
        raise ValueError("Incomplete case package")
    raw = existing.read(_MAX_BYTES + 1) if existing else b"{}"
    if len(raw) > _MAX_BYTES:
        raise ValueError("Catalog too large")
    catalog = _RECORD.validate_json(raw)
    merge_approval(
        catalog,
        {
            **bind_ontology(manifest, _CAPABILITY, listing, package=_PACKAGE),
            "capability_id": _CAPABILITY,
            "capability_version": manifest.version,
            "capability_binding": {
                "artifact_sha256": image_digest.removeprefix("sha256:"),
                "projection_version": 1,
                "input_path": "data",
                "output_key": "case_proposal",
            },
            "frontend": _RECORD.validate_json(
                descriptor.model_dump_json(
                    by_alias=True, exclude_defaults=True, exclude_none=True
                )
            ),
            "marketplace": _RECORD.validate_json(
                listing.model_dump_json(
                    by_alias=True, exclude_defaults=True, exclude_none=True
                )
            ),
        },
    )
    output = json.dumps(catalog, indent=2, ensure_ascii=False) + "\n"
    if len(output.encode()) > _MAX_BYTES:
        raise ValueError("Catalog too large")
    return output


class _Options(argparse.Namespace):
    image_digest: str
    existing_catalog: bool


def main() -> None:
    """Write the proposed catalog to standard output for independent review."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image-digest", required=True)
    parser.add_argument("--existing-catalog", action="store_true")
    options = parser.parse_args(namespace=_Options())
    try:
        result = approval(
            options.image_digest,
            sys.stdin.buffer if options.existing_catalog else None,
        )
    except (OSError, ValueError):
        parser.exit(1, "Invalid release or conflicting catalog\n")
    print(result, end="")


if __name__ == "__main__":
    main()
