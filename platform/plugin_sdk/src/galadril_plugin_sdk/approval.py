"""Operator-side assembly of immutable Registry release catalogs."""

from hashlib import sha256
from pathlib import Path

from pydantic import JsonValue

from galadril_plugin_sdk.contracts import PluginManifest
from galadril_plugin_sdk.marketplace import MarketplaceDescriptor


def _source_digest(root: Path, paths: tuple[str, ...]) -> str:
    """Match Registry's sorted, little-endian length-prefixed UTF-8 frames."""
    digest = sha256()
    remaining = 512 * 1024
    for path in sorted(paths):
        with (root / path).open("rb") as stream:
            content = stream.read(remaining + 1)
        if not content or len(content) > remaining:
            raise ValueError("Invalid package byte count")
        content.decode("utf-8")
        remaining -= len(content)
        for frame in (path.encode(), content):
            digest.update(len(frame).to_bytes(8, "little"))
            digest.update(frame)
    return digest.hexdigest()


def bind_ontology(
    manifest: PluginManifest,
    capability_id: str,
    listing: MarketplaceDescriptor,
    *,
    package: Path | None = None,
) -> dict[str, JsonValue]:
    """Bind the reviewed business context to its package and owner release."""
    descriptor = manifest.frontend.get(capability_id)
    if descriptor is None or descriptor.business_context is None:
        raise ValueError("Missing business context")
    name = descriptor.business_context.ontology_id
    external = manifest.ontology_dependencies.get(name)
    binding: dict[str, JsonValue] = {"ontology_id": name}
    if external is not None:
        owner = external.plugin_id
        release = manifest.requires[owner]
        version = external.version
        if listing.installation is None or not any(
            dependency.capability_id.partition(".")[0] == owner
            and dependency.version == release
            for dependency in listing.installation.dependencies
        ):
            raise ValueError(
                "Missing owner release in marketplace dependencies"
            )
    else:
        owner, release = manifest.id, manifest.version
        (local,) = (item for item in manifest.ontologies if item.id == name)
        version = local.version
        if package is None:
            raise ValueError("Missing local package root")
        binding["source_sha256"] = _source_digest(package, local.files)
    binding["origin"] = {
        "plugin_id": owner,
        "plugin_version": release,
        "package_version": version,
    }
    return {"ontology_binding": binding}


def merge_approval(
    catalog: dict[str, JsonValue], release: dict[str, JsonValue]
) -> None:
    """Preserve old versions and reject conflicting approvals."""
    releases = catalog.setdefault("capabilities", [])
    legacy = catalog.get("legacy_capabilities", [])
    if not isinstance(legacy, list):
        raise ValueError("Invalid existing legacy approvals")
    for entry in legacy:
        if not isinstance(entry, dict):
            raise ValueError("Invalid existing legacy approval")
        if entry.get("capability_id") == release["capability_id"]:
            raise ValueError("Operator review must replace the legacy approval")
    if not isinstance(releases, list):
        raise ValueError("Invalid existing approval catalog")
    matched = False
    for previous in releases:
        if not isinstance(previous, dict):
            raise ValueError("Invalid existing release")
        if (
            previous.get("capability_id") == release["capability_id"]
            and previous.get("capability_version")
            == release["capability_version"]
        ):
            if matched or previous != release:
                raise ValueError(
                    "Changing an approved release requires a new version"
                )
            matched = True
    if not matched:
        releases.append(release)
