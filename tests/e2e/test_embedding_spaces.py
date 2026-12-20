"""Verify authenticated searches across independent, same-size replay spaces."""

import json
from collections.abc import Sequence
from uuid import uuid4

import psycopg
import pytest
from assertions import eventually, require_mapping, require_sequence
from clients import (
    OUTSIDER_ID,
    POSTGRES_DSN,
    TENANT_ID,
    UPLOADER_ID,
    GraphQLOperationError,
    RelationshipSpec,
    authenticated_token,
    vision_database_ready,
)
from embedding_fixture import replay_profiles
from galadril_scribe.retrieval_contracts import EmbedTexts
from gateway_scenario import (
    GatewayScenario,
    gateway_scenario,
    provision_document_contract,
    require_nonempty_string_field,
)
from pengolo_library import execute_pengolo_mutation, upload_pengolo_file
from retrieval_benchmark import (
    Benchmark,
    CachedEmbedder,
    cosine,
    load_benchmark,
)

_OTHER = "isolated_e2e_tenant"
_ENTITY = "embedding_probe"
_EVENT = "embedding_observation"
pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


async def _initialize_tenants(scenario: GatewayScenario) -> None:
    """Create both Registry tenants through ordinary authoring, with equal grants."""
    for tenant in (TENANT_ID, _OTHER):
        await scenario.spicedb.touch(
            RelationshipSpec("tenant", tenant, "member", "user", UPLOADER_ID),
            RelationshipSpec(
                "tenant", tenant, "administrator", "user", UPLOADER_ID
            ),
            RelationshipSpec(
                "entity_state",
                f"{tenant}/{_ENTITY}",
                "parent",
                "tenant",
                tenant,
            ),
            RelationshipSpec(
                "event", f"{tenant}/{_EVENT}", "parent", "tenant", tenant
            ),
        )
        result = await scenario.gateway.execute(
            authenticated_token(UPLOADER_ID, tenant_id=tenant),
            """mutation($files:[GolSourceFileInput!]!) {
              saveGolOntology(ontologyId:"e2e.embedding",displayName:"Embedding",files:$files) {
                summary { sourceRevision }
              }
            }""",
            {
                "files": [
                    {
                        "path": "main.gol",
                        "text": 'ontology e2e.embedding version "1.0.0" {}',
                    }
                ]
            },
        )
        assert result.get("saveGolOntology")
    await scenario.spicedb.touch(
        RelationshipSpec(
            "entity_state",
            f"{TENANT_ID}/{_ENTITY}",
            "reader",
            "user",
            OUTSIDER_ID,
        )
    )


async def _seed_observations(data: Benchmark) -> None:
    """Persist replay outputs alongside legacy, mismatched and cross-tenant rows."""
    replay = CachedEmbedder(data)
    async with await psycopg.AsyncConnection.connect(
        POSTGRES_DSN
    ) as connection:
        for space in replay_profiles():
            response = await replay.embed(
                EmbedTexts(
                    purpose="entity",
                    texts=(data.documents[0].text,),
                    execution_id=space.index.execution_id,
                )
            )
            assert response.encoder == space.index
            (vector,) = response.vectors
            artifact = space.index.artifact_sha256
            assert artifact is not None
            pin: dict[str, str] = {
                "model_name": space.index.model,
                "model_version": space.index.revision,
                "embedding_profile": space.space_id,
                "embedding_execution_id": space.index.execution_id,
                "embedding_artifact_sha256": artifact,
            }
            receipt = {"gol_receipt": f"fixture-{uuid4().hex}"}
            rows: tuple[tuple[str, dict[str, str], dict[str, str]], ...] = (
                (TENANT_ID, pin, receipt),
                (_OTHER, pin, receipt),
                (TENANT_ID, pin, {}),
                (TENANT_ID, {**pin, "event_id": "unrelated"}, receipt),
                (TENANT_ID, {**pin, "model_version": "wrong"}, receipt),
                (TENANT_ID, {}, receipt),
                (
                    TENANT_ID,
                    {**pin, "embedding_artifact_sha256": "f" * 64},
                    receipt,
                ),
                (
                    TENANT_ID,
                    {**pin, "embedding_execution_id": space.query.execution_id},
                    receipt,
                ),
            )
            for tenant, provenance, evidence in rows:
                await connection.execute(
                    """INSERT INTO entity_embeddings
                       (tenant_id,id,entity_id,modality,embedding,embedding_profile,metadata)
                       VALUES (%s,%s,%s,'text',%s::vector,%s,%s::jsonb)""",
                    (
                        tenant,
                        uuid4().hex,
                        _ENTITY,
                        json.dumps(vector),
                        provenance.get("embedding_profile"),
                        json.dumps(
                            {
                                "event_id": _EVENT,
                                "gol_value": {
                                    "event_id": _EVENT,
                                    "entity_id": _ENTITY,
                                    "tenant_id": tenant,
                                    "modality": "text",
                                    **provenance,
                                },
                                **evidence,
                            }
                        ),
                    ),
                )


async def _check_entities(scenario: GatewayScenario, data: Benchmark) -> None:
    query = data.queries[0].text

    async def search(token: str, space: str) -> Sequence[object]:
        result = await scenario.gateway.execute(
            token,
            """query($query:String!,$space:String!) {
              searchEmbeddings(queryText:$query,embeddingProfile:$space,modality:"text",k:10) {
                entityId embeddingProfile score
              }
            }""",
            {"query": query, "space": space},
        )
        return require_sequence(result.get("searchEmbeddings"), "entity hits")

    assert not await search(scenario.uploader_token, "0" * 64)
    isolated = authenticated_token(UPLOADER_ID, tenant_id=_OTHER)
    for space in replay_profiles():
        (raw,) = await search(scenario.uploader_token, space.space_id)
        hit = require_mapping(raw, "entity hit")
        assert hit.get("entityId") == _ENTITY
        assert hit.get("embeddingProfile") == space.space_id
        expected = 1 - cosine(
            data.vector(query, True), data.vector(data.documents[0].text)
        )
        assert hit.get("score") == pytest.approx(expected, abs=1e-4)
        assert not await search(scenario.outsider_token, space.space_id)
        assert not await search(isolated, space.space_id)

    grant = RelationshipSpec(
        "event", f"{TENANT_ID}/{_EVENT}", "reader", "user", OUTSIDER_ID
    )
    await scenario.spicedb.touch(grant)
    preferred, _ = replay_profiles()
    (visible,) = await search(scenario.outsider_token, preferred.space_id)
    assert (
        require_mapping(visible, "shared observation").get("entityId")
        == _ENTITY
    )
    await scenario.spicedb.delete(grant)
    assert not await search(scenario.outsider_token, preferred.space_id)


async def _check_documents(scenario: GatewayScenario, data: Benchmark) -> None:
    uploaded = await upload_pengolo_file(
        scenario.gateway,
        content=data.documents[0].text.encode(),
        name="recording.txt",
    )
    source = require_nonempty_string_field(uploaded, "id")
    submitted = await scenario.gateway.execute(
        scenario.uploader_token,
        "mutation($id:String!){indexDocument(id:$id)}",
        {"id": source},
    )
    assert submitted.get("indexDocument") is True
    spaces = replay_profiles()

    async def both_indexed() -> bool:
        async with await psycopg.AsyncConnection.connect(
            POSTGRES_DSN
        ) as connection:
            cursor = await connection.execute(
                """SELECT DISTINCT f.profile_id, f.index_execution_id
                   FROM retrieval_features f JOIN retrieval_units u
                   ON u.tenant_id=f.tenant_id AND u.id=f.unit_id AND u.revision=f.revision
                   JOIN pengolo_records r ON r.tenant_id=u.tenant_id AND r.kind='file'
                   AND r.id=u.source_id AND r.data#>>'{retrieval,revision}'=u.revision
                   WHERE f.tenant_id=%s AND u.source_id=%s AND f.ordinal=-1
                   AND u.enriched AND f.index_execution_id IS NOT NULL
                   AND r.data#>>'{retrieval,profileId}'=%s""",
                (TENANT_ID, source, spaces[0].space_id),
            )
            rows: Sequence[tuple[object, ...]] = await cursor.fetchall()
            return set(rows) == {
                (s.space_id, s.index.execution_id) for s in spaces
            }

    await eventually(
        both_indexed,
        timeout_seconds=180,
        description="document index for both authorized executions",
    )
    assert spaces[0].space_id > spaces[1].space_id
    for selected in (None, *spaces):
        space = selected or spaces[0]
        result = await scenario.gateway.execute(
            scenario.uploader_token,
            """query($input:DocumentSearchInput!) {
              documentSearch(input:$input) { hits { sourceId similarity } embeddingProfile }
            }""",
            {
                "input": {
                    "query": data.queries[0].text,
                    "mode": "semantic",
                    "fileIds": [source],
                    "embeddingProfile": selected.space_id if selected else None,
                    "minSimilarity": -1.0,
                    "limit": 5,
                }
            },
        )
        page = require_mapping(result.get("documentSearch"), "document page")
        assert page.get("embeddingProfile") == space.space_id
        (raw,) = require_sequence(page.get("hits"), "document hits")
        hit = require_mapping(raw, "document hit")
        assert hit.get("sourceId") == source
        expected = cosine(
            data.vector(data.queries[0].text, True),
            data.vector(data.documents[0].text),
        )
        assert hit.get("similarity") == pytest.approx(expected, abs=1e-4)


async def _check_tenant_and_generation(scenario: GatewayScenario) -> None:
    """The same account in another tenant needs a separate publication and grants."""
    token = authenticated_token(UPLOADER_ID, tenant_id=_OTHER)
    query = "query { uploadDestinations { scope } }"

    async def library_visible() -> bool:
        result = await scenario.gateway.execute(token, query)
        return any(
            require_mapping(row, "logical destination").get("scope")
            == "library"
            for row in require_sequence(
                result.get("uploadDestinations"), "destinations"
            )
        )

    assert not await library_visible()
    await provision_document_contract(
        scenario.gateway, scenario.spicedb, token, _OTHER
    )
    assert await library_visible()
    other = await upload_pengolo_file(
        scenario.gateway,
        content=b"Isolated library content",
        name="recording.txt",
        tenant=_OTHER,
    )
    file_id = require_nonempty_string_field(other, "id")
    with pytest.raises(GraphQLOperationError):
        await execute_pengolo_mutation(
            scenario.gateway, "pengoloDownload", {"id": file_id}
        )
    key = "-".join(
        part.encode().hex()
        for part in (
            _OTHER,
            "galadril.ingestion",
            "LibraryDocument",
            "ingestion:library",
        )
    )
    writer = RelationshipSpec(
        "gol_resource", key, "writers", "user", UPLOADER_ID
    )
    reader = RelationshipSpec(
        "gol_resource", key, "readers", "user", UPLOADER_ID
    )
    await scenario.spicedb.delete(writer)
    await scenario.spicedb.delete(reader)
    assert not await library_visible()
    with pytest.raises(GraphQLOperationError):
        await execute_pengolo_mutation(
            scenario.gateway, "pengoloDownload", {"id": file_id}, tenant=_OTHER
        )
    await scenario.spicedb.touch(reader)
    assert not await library_visible()
    response = await execute_pengolo_mutation(
        scenario.gateway, "pengoloDownload", {"id": file_id}, tenant=_OTHER
    )
    assert require_mapping(response, "authorized receipt").get("url")


async def test_embedding_spaces() -> None:
    """Select one compatible space and retain independent evidence permissions."""
    async with gateway_scenario(
        models=True, tenant_aliases=(_OTHER,)
    ) as scenario:
        await scenario.environment.prepare_vision_database()
        await eventually(
            vision_database_ready,
            timeout_seconds=180,
            description="Vision embedding schema readiness",
        )
        await _initialize_tenants(scenario)
        data = load_benchmark()
        await _seed_observations(data)
        await _check_entities(scenario, data)
        await _check_documents(scenario, data)
        await _check_tenant_and_generation(scenario)


if __name__ == "__main__":
    raise SystemExit(
        pytest.main([__file__, "--import-mode=importlib", "--capture=no"])
    )
