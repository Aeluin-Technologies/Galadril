"""Operator side of a test-only package and the bound proposal worker."""

import hashlib
import json
from importlib.resources import files

from galadril_plugin_runtime import PluginRegistry
from galadril_plugin_sdk.contracts import PluginManifest
from galadril_plugin_sdk.frontend import BusinessContext
from galadril_plugin_sdk.knowledge import Observations
from galadril_plugin_sdk.ontologies import GolSource
from pydantic import JsonValue, TypeAdapter

from plugins.proposal_worker import ProposalBinding, ProposalWorker

CAPABILITY = "paths.algorithm.edges"
VERSION = "1.0.0"
_PACKAGE = files("galadril_plugins.paths")
_MANIFEST = PluginManifest.model_validate_json(
    _PACKAGE.joinpath("plugin.json").read_bytes()
)


def business_context() -> BusinessContext:
    """Resolve the approved root selector from the installed manifest."""
    context = _MANIFEST.frontend[CAPABILITY].business_context
    if context is None:
        raise AssertionError("Missing graph context")
    return context


def ontology_source() -> tuple[tuple[str, str], ...]:
    """Retrieve original source bytes through the package inventory."""
    (package,) = PluginRegistry([_MANIFEST]).ontology_packages()
    assert package["id"] == business_context().ontology_id
    (graph,) = TypeAdapter(list[GolSource]).validate_python(package["files"])
    return ((graph.path, graph.text),)


def _fingerprint() -> str:
    digest = hashlib.sha256()
    for path in ("__init__.py", "plugin.json", "graph.gol", "edges.py"):
        digest.update(
            hashlib.sha256(_PACKAGE.joinpath(path).read_bytes()).digest()
        )
    return digest.hexdigest()


def approved_catalog() -> bytes:
    """Scope this disposable operator catalog to one exact fixture artifact."""
    descriptor = _MANIFEST.frontend[CAPABILITY]
    release = {
        "capability_id": CAPABILITY,
        "capability_version": VERSION,
        "capability_binding": {
            "artifact_sha256": _fingerprint(),
            "projection_version": 1,
            "input_path": "data",
            "output_key": "graph",
        },
        "frontend": descriptor.model_dump(
            mode="json", by_alias=True, exclude_defaults=True, exclude_none=True
        ),
        "marketplace": {
            "name": "Paths",
            "description": "Propose directed observations.",
            "publisher": "Galadril test fixture",
            "origin": "official",
        },
    }
    return json.dumps({"capabilities": [release]}).encode()


def propose(source: Observations, release: str) -> dict[str, JsonValue]:
    """Run the actual worker and adapt the reviewed output to Vision's envelope."""
    binding = ProposalBinding(
        capability_id=CAPABILITY,
        capability_version=VERSION,
        publication_sha256=release,
        artifact_sha256=_fingerprint(),
    )
    worker = ProposalWorker(PluginRegistry([_MANIFEST]), binding, "edges")
    result = worker.execute(
        "edges",
        {
            "plugin_binding": binding.model_dump(mode="json"),
            "data": TypeAdapter(JsonValue).validate_json(
                source.model_dump_json()
            ),
            "parameters": {},
        },
    )
    output = result.get("output")
    if result.get("type") != "completed" or not isinstance(output, dict):
        raise AssertionError("Missing graph proposal")
    return {"algorithm_results": {"graph": output["proposal"]}}
