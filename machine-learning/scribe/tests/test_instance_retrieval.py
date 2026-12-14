"""Ranking may only project the exact, still admitted GOL neighborhood."""

import asyncio
import hashlib
import math

import httpx
import pytest
from galadril_plugin_sdk.instances import (
    DefinitionPin,
    Instance,
    InstanceBody,
    ModelContext,
)
from galadril_scribe.dependencies import Dependencies
from galadril_scribe.instance_retrieval import ProfiledModelContext
from galadril_scribe.media import StorageMedia
from galadril_scribe.plugin_context_tool import rank_references
from galadril_scribe.retrieval_contracts import EmbeddedTexts, EmbedTexts
from galadril_scribe.retrieval_runtime import DocumentRuntime
from graph_fixture import graph_profile

_ROOT = "4385a70e-5ecf-47ad-ab02-977976bb74ef"
_PEER = "90731d2a-04c2-42fe-be60-e67ac4b07f35"
_LINK = "2db08796-590b-4858-808b-ebdceac55250"


def _context() -> ModelContext:
    definition = DefinitionPin(
        ontology_id="sample.inventory",
        module_version="1.0.0",
        source_revision="rev1",
        generation="a" * 32,
        sha256="b" * 64,
        symbol="Sample",
        kind="entity",
    )
    root = Instance(
        tenant_id="tenant",
        actor_id="actor",
        installation_id="afd6d364-9106-48bf-b498-86faa632da61",
        workspace_id="d291a327-879b-45ed-8473-e713b2c78cd8",
        instance_id=_ROOT,
        revision=1,
        definition=definition,
        body=InstanceBody(
            fields={"name": "private-value"}, documents=("c" * 32,)
        ),
        state="active",
    )
    peer = root.model_copy(update={"instance_id": _PEER})
    link = root.model_copy(
        update={
            "instance_id": _LINK,
            "definition": definition.model_copy(
                update={"symbol": "Connection", "kind": "relation"}
            ),
            "body": InstanceBody(
                roles={"source": (_ROOT,), "destination": (_PEER,)}
            ),
        }
    )
    return ModelContext(version=1, instances=(root, peer, link))


def approved(context: ModelContext, version: str = "1") -> ProfiledModelContext:
    return ProfiledModelContext(
        context=context, embedding_profile=graph_profile(version)
    )


def unit_vector(text: str) -> tuple[float, ...]:
    raw = tuple(
        (byte + 1) / 256 for byte in hashlib.sha256(text.encode()).digest()[:4]
    )
    length = math.hypot(*raw)
    return tuple(value / length for value in raw)


class LocalVectors:
    def __init__(self) -> None:
        self.inputs: list[str] = []

    async def embed(self, request: EmbedTexts) -> EmbeddedTexts:
        self.inputs.extend(request.texts)
        encoder = (
            graph_profile().query if request.query else graph_profile().index
        )
        assert request.execution_id == encoder.execution_id
        return EmbeddedTexts(
            profile_id=encoder.execution_id,
            encoder=encoder,
            vectors=tuple(unit_vector(text) for text in request.texts),
        )


def test_authorized_role_graph_is_local_ephemeral_and_returns_only_references() -> (
    None
):
    vectors = LocalVectors()
    runtime = DocumentRuntime(embedder=vectors)
    reads = 0

    async def load() -> ProfiledModelContext:
        nonlocal reads
        reads += 1
        return approved(_context())

    async def run() -> None:
        try:
            batches: list[list[str]] = []
            for _ in range(2):
                start = len(vectors.inputs)
                hits = await runtime.rank_instances("destination", _ROOT, load)
                batches.append(vectors.inputs[start:])
                assert {hit.instance_id for hit in hits} == {
                    _ROOT,
                    _PEER,
                    _LINK,
                }
                assert [hit.rank for hit in hits] == [1, 2, 3]
                for hit in hits:
                    assert hit.source == "gol_association" and hit.revision == 1
                    assert set(hit.model_dump()) == {
                        "instance_id",
                        "revision",
                        "rank",
                        "source",
                    }
            assert batches[0] == batches[1]
        finally:
            await runtime.close()

    asyncio.run(run())
    assert reads == 6
    texts = " ".join(vectors.inputs)
    assert texts.count("Connection source") >= 2
    for private in (
        _ROOT,
        _PEER,
        _LINK,
        "private-value",
        "c" * 32,
        "tenant",
        "actor",
    ):
        assert private not in texts


@pytest.mark.parametrize("stage", [1, 2, 3])
def test_revocation_disallows_construction_propagation_or_disclosure(
    stage: int,
) -> None:
    vectors = LocalVectors()
    runtime = DocumentRuntime(embedder=vectors)
    calls = 0

    async def load() -> ProfiledModelContext:
        nonlocal calls
        calls += 1
        if calls == stage:
            raise PermissionError("private-value")
        return approved(_context())

    with pytest.raises(ValueError, match="^Instance ranking unavailable$"):
        asyncio.run(runtime.rank_instances("destination", _ROOT, load))
    assert calls == stage
    if stage == 1:
        assert not vectors.inputs


@pytest.mark.parametrize(
    "change",
    [
        "tenant_id",
        "actor_id",
        "workspace_id",
        "installation_id",
        "state",
        "generation",
        "missing",
        "revision",
    ],
)
def test_scope_and_revision_changes_never_return_partial_results(
    change: str,
) -> None:
    vectors = LocalVectors()
    runtime = DocumentRuntime(embedder=vectors)
    reads = 0

    async def load() -> ProfiledModelContext:
        nonlocal reads
        reads += 1
        context = _context()
        root, peer, link = context.instances
        if change == "missing":
            return approved(
                context.model_copy(update={"instances": (root, link)})
            )
        if change == "generation":
            peer = peer.model_copy(
                update={
                    "definition": peer.definition.model_copy(
                        update={"generation": "d" * 32}
                    )
                }
            )
        elif change == "revision":
            if reads == 3:
                peer = peer.model_copy(update={"revision": 2})
        else:
            peer = peer.model_copy(
                update={change: "retired" if change == "state" else _PEER}
            )
        return approved(
            context.model_copy(update={"instances": (root, peer, link)})
        )

    with pytest.raises(ValueError, match="^Instance ranking unavailable$"):
        asyncio.run(runtime.rank_instances("destination", _ROOT, load))
    if change != "revision":
        assert not vectors.inputs


def test_a_peer_cannot_replace_the_host_selected_root() -> None:
    vectors = LocalVectors()
    runtime = DocumentRuntime(embedder=vectors)

    async def load() -> ProfiledModelContext:
        return approved(_context())

    with pytest.raises(ValueError, match="Instance ranking unavailable"):
        asyncio.run(runtime.rank_instances("destination", _PEER, load))
    assert not vectors.inputs


def test_changed_profile_prevents_release_even_for_the_same_context() -> None:
    runtime = DocumentRuntime(embedder=LocalVectors())
    reads = 0

    async def load() -> ProfiledModelContext:
        nonlocal reads
        reads += 1
        return approved(_context(), "2" if reads == 3 else "1")

    with pytest.raises(ValueError, match="Instance ranking unavailable"):
        asyncio.run(runtime.rank_instances("destination", _ROOT, load))
    assert reads == 3


def test_single_entity_still_requires_authority_and_a_matching_root() -> None:
    vectors = LocalVectors()
    runtime = DocumentRuntime(embedder=vectors)

    async def load() -> ProfiledModelContext:
        return approved(
            ModelContext(version=1, instances=_context().instances[:1])
        )

    async def run() -> None:
        with pytest.raises(ValueError, match="^Instance ranking unavailable$"):
            await runtime.rank_instances("sample", _PEER, load)
        assert not vectors.inputs
        hits = await runtime.rank_instances("sample", _ROOT, load)
        assert tuple(hit.instance_id for hit in hits) == (_ROOT,)

    asyncio.run(run())


def test_delegated_tool_rechecks_after_upstream_propagation() -> None:
    calls = 0

    def handle(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        assert request.content == b'{"operation":"plugin_context"}'
        if calls == 6:
            return httpx.Response(403, text="private-value")
        return httpx.Response(
            200, content=approved(_context()).model_dump_json()
        )

    async def run() -> None:
        runtime = DocumentRuntime(embedder=LocalVectors())
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(handle)
        ) as client:
            deps = Dependencies(
                client,
                "http://gateway/tools",
                "grant",
                None,
                StorageMedia(client),
            )
            result = await rank_references(
                deps, "destination", _ROOT, runtime.rank_instances
            )
            assert _LINK in result and "private-value" not in result
            denied = await rank_references(
                deps, "destination", _ROOT, runtime.rank_instances
            )
            assert denied == '{"status":"unavailable"}'
        await runtime.close()

    asyncio.run(run())
    assert calls == 6


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__]))
