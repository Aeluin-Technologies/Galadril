"""Prepare the reviewed French administrative litigation proposal image and Studio release for Registry."""

import argparse
import json
import re
import sys
from pathlib import Path
from typing import BinaryIO

from galadril_plugin_sdk import MarketplaceDescriptor, PluginManifest
from galadril_plugin_sdk.approval import bind_ontology, merge_approval
from pydantic import JsonValue, TypeAdapter

_PACKAGE = (
    Path(__file__).absolute().parents[1]
    / "src/galadril_plugins/recours_contentieux_administratif"
)
_CAPABILITY = "recours_contentieux_administratif.algorithm.propose_evidence"
_REVIEW = "recours_contentieux_administratif.algorithm.review_evidence"
_RECORD = TypeAdapter(dict[str, JsonValue])
_MAX_BYTES = 256 * 1024


def approval(image_digest: str, existing: BinaryIO | None) -> str:
    """Check packaged resources and merge only an immutable proposal release."""
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", image_digest):
        raise ValueError("Invalid image digest")
    manifest = PluginManifest.model_validate_json(
        (_PACKAGE / "plugin.json").read_bytes()
    )
    listing = MarketplaceDescriptor.model_validate_json(
        (_PACKAGE / "marketplace.json").read_bytes()
    )
    descriptor = manifest.frontend.get(_CAPABILITY)
    if not descriptor or not descriptor.business_context:
        raise ValueError("Incomplete proposal package")
    raw = existing.read(_MAX_BYTES + 1) if existing else b"{}"
    if len(raw) > _MAX_BYTES:
        raise ValueError("Catalog too large")
    catalog = _RECORD.validate_json(raw)
    for capability, key in ((_CAPABILITY, "evidence"), (_REVIEW, "review")):
        binding = manifest.bindings.get(capability)
        if binding is None or binding.proposal is None:
            raise ValueError("Missing pipeline proposal")
        release: dict[str, JsonValue] = {
            "capability_id": capability,
            "capability_version": manifest.version,
            "capability_binding": {
                "artifact_sha256": image_digest.removeprefix("sha256:"),
                "projection_version": 1,
                "input_path": "record.raw_payload.review",
                "output_key": key,
            },
        }
        if capability == _CAPABILITY:
            release.update(bind_ontology(manifest, capability, listing))
            release["frontend"] = _RECORD.validate_json(
                descriptor.model_dump_json(
                    by_alias=True, exclude_defaults=True, exclude_none=True
                )
            )
            release["marketplace"] = _RECORD.validate_json(
                listing.model_dump_json(
                    by_alias=True, exclude_defaults=True, exclude_none=True
                )
            )
        merge_approval(catalog, release)
    output = json.dumps(catalog, indent=2, ensure_ascii=False) + "\n"
    if len(output.encode()) > _MAX_BYTES:
        raise ValueError("Catalog too large")
    return output


class _Options(argparse.Namespace):
    image_digest: str
    existing_catalog: bool


def main() -> None:
    """Emit the catalog to stdout without publishing or activating it."""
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
