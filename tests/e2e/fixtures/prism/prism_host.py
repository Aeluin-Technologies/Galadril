"""Compose the test operator catalog and run the neutral packaged algorithm."""

import hashlib
import json
from importlib.resources import files

from galadril_plugin_runtime import PluginRegistry
from galadril_plugin_sdk.contracts import PluginManifest
from galadril_plugin_sdk.frontend import BusinessContext
from pydantic import JsonValue

from plugins.proposal_worker import ProposalBinding, ProposalWorker

CAPABILITY = "prism.algorithm.sample"
VERSION = "1.0.0"
_PACKAGE = files("galadril_plugins.prism")


def _manifest() -> PluginManifest:
    return PluginManifest.model_validate_json(
        _PACKAGE.joinpath("plugin.json").read_bytes()
    )


def business_context() -> BusinessContext:
    """Return the reviewed declaration without granting access to instance data."""
    context = _manifest().frontend[CAPABILITY].business_context
    if context is None:
        raise AssertionError("Missing context")
    return context


def ontology_source() -> str:
    """Load the module through ordinary manifest validation and package resolution."""
    (package,) = PluginRegistry([_manifest()]).ontology_packages()
    (source,) = _manifest().ontologies
    assert package["id"] == source.id == business_context().ontology_id
    (path,) = source.files
    return _PACKAGE.joinpath(path).read_text(encoding="utf-8")


def _artifact_digest() -> str:
    """Fingerprint this local test distribution, which is not an OCI image."""
    digest = hashlib.sha256()
    for path in ("__init__.py", "plugin.json", "samples.gol", "samples.py"):
        digest.update(
            hashlib.sha256(_PACKAGE.joinpath(path).read_bytes()).digest()
        )
    return digest.hexdigest()


def approved_catalog() -> bytes:
    """Bind the identical presentation contract to this isolated operator catalog."""
    descriptor = _manifest().frontend[CAPABILITY]
    release = {
        "capability_id": CAPABILITY,
        "capability_version": VERSION,
        "capability_binding": {
            "artifact_sha256": _artifact_digest(),
            "projection_version": 1,
            "input_path": "data",
            "output_key": "sample",
        },
        "frontend": descriptor.model_dump(
            mode="json", by_alias=True, exclude_defaults=True, exclude_none=True
        ),
        "marketplace": {
            "name": "Prism",
            "description": "Propose a sample from an observation.",
            "publisher": "Galadril test fixture",
            "origin": "official",
        },
    }
    return json.dumps({"capabilities": [release]}).encode()


def propose(
    data: dict[str, JsonValue], publication: str
) -> dict[str, JsonValue]:
    """Exercise the protocol worker and map its output to Vision's result envelope."""
    binding = ProposalBinding(
        capability_id=CAPABILITY,
        capability_version=VERSION,
        publication_sha256=publication,
        artifact_sha256=_artifact_digest(),
    )
    worker = ProposalWorker(PluginRegistry([_manifest()]), binding, "sample")
    result = worker.execute(
        "sample",
        {
            "plugin_binding": binding.model_dump(mode="json"),
            "data": data,
            "parameters": {},
        },
    )
    output = result.get("output")
    if result.get("type") != "completed" or not isinstance(output, dict):
        raise AssertionError("Missing worker result")
    return {"algorithm_results": {"sample": output["proposal"]}}
