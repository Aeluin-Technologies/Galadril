"""Vision integration tests for Registry-derived execution contexts."""

from __future__ import annotations

from typing import Never

import pytest
from galadril_ontology import (
    GolLease,
    GolRequest,
    GolRuntimeManager,
    GolSymbolKind,
)
from galadril_vision.common.eskg import (
    GraphNodeKind,
    resolve_gol_reference,
)


class StubRegistryStore:
    """Returns a pre-derived Registry response without semantic fallback."""

    __slots__ = ("_response", "load_count")

    def __init__(self, response: GolLease | Exception) -> None:
        self._response = response
        self.load_count = 0

    async def open(self, request: GolRequest, admission: str) -> GolLease:
        del request, admission
        self.load_count += 1
        if isinstance(self._response, Exception):
            raise self._response
        return self._response

    async def resume(self, *_args: object, **_kwargs: object) -> Never:
        raise AssertionError("Unexpected lineage resumption")

    def protected(self, *_args: object, **_kwargs: object) -> Never:
        raise AssertionError("Unexpected protected effect")

    def authorized_reads(self, *_args: object, **_kwargs: object) -> Never:
        raise AssertionError("Unexpected state read")


def _registry_slice() -> GolLease:
    return GolLease.model_validate(
        {
            "tenantId": "tenant-a",
            "ontologyId": "core",
            "ontologyVersion": "1.0.0",
            "sourceRevision": "1" * 32,
            "generationId": "2" * 32,
            "contextId": "server-context",
            "symbols": [
                {
                    "key": "core::Customer",
                    "name": "Customer",
                    "version": "1.0.0",
                    "kind": "entity",
                }
            ],
        }
    )


@pytest.mark.anyio
async def test_graph_classification_pins_active_registry_revision() -> None:
    manager = GolRuntimeManager(StubRegistryStore(_registry_slice()))
    request = GolRequest(
        sourceObjectId="raw:tenant-a/source/object",
        tenantId="tenant-a",
        pipelineId="vision",
        pipelineRevisionId="pipeline-revision",
        blockId="sink",
    )
    async with manager.bind(request, admission="server-admission"):
        reference = resolve_gol_reference(
            "core::Customer", "tenant-a", GraphNodeKind.ENTITY
        )
        assert reference is not None
        assert reference.source_revision == "1" * 32
        assert reference.ontology_id == "core"
        assert reference.symbol_kind == GolSymbolKind.ENTITY
        with pytest.raises(ValueError, match="kind"):
            resolve_gol_reference(
                "core::Customer", "tenant-a", GraphNodeKind.STATE
            )
        with pytest.raises(ValueError, match="tenant"):
            resolve_gol_reference(
                "core::Customer", "tenant-b", GraphNodeKind.ENTITY
            )
        with pytest.raises(ValueError, match="unavailable"):
            resolve_gol_reference(
                "core::Missing", "tenant-a", GraphNodeKind.ENTITY
            )
    with pytest.raises(ValueError, match="GOL calculation"):
        resolve_gol_reference(
            "core::Customer", "tenant-a", GraphNodeKind.ENTITY
        )
    assert resolve_gol_reference(None, "tenant-a", GraphNodeKind.ENTITY) is None


@pytest.fixture
def anyio_backend() -> str:
    """Runs async contracts on the production asyncio backend."""
    return "asyncio"


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "--import-mode=importlib"]))
