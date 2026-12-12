"""Prepare declarative frontend metadata for a Registry approval."""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from pathlib import Path

from galadril_plugin_sdk import FrontendDescriptor, PluginManifest
from pydantic import BaseModel

_MAX_MANIFEST_BYTES = 256 * 1024


class _PackageOptions(BaseModel):
    manifest: Path
    capability: str


def package_frontend(
    manifest: PluginManifest, capability: str
) -> FrontendDescriptor:
    """Return one owned declaration for the operator's release approval.

    Raises:
        ValueError: The selected capability has no frontend declaration.
    """
    descriptor = manifest.frontend.get(capability)
    if descriptor is None:
        raise ValueError("Capability has no frontend contribution")
    return descriptor


def main(argv: Sequence[str] | None = None) -> None:
    """Print the frontend approval JSON without publishing or activating it."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", help="Path to the plugin manifest")
    parser.add_argument("capability", help="Exact capability ID")
    options = _PackageOptions.model_validate(vars(parser.parse_args(argv)))
    try:
        with options.manifest.open("rb") as stream:
            contents = stream.read(_MAX_MANIFEST_BYTES + 1)
        if not contents or len(contents) > _MAX_MANIFEST_BYTES:
            raise ValueError("Invalid plugin manifest size")
        manifest = PluginManifest.model_validate_json(contents)
        descriptor = package_frontend(manifest, options.capability)
    except (OSError, ValueError):
        parser.exit(2, "Invalid plugin frontend manifest or capability.\n")
    print(descriptor.model_dump_json(exclude_none=True, exclude_defaults=True))


if __name__ == "__main__":
    main()
