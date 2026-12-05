"""Verifies SpiceDB connection, relationship encoding and write isolation."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from authzed.api.v1 import (
    ObjectReference,
    Relationship,
    RelationshipUpdate,
    SubjectReference,
    WriteRelationshipsRequest,
    WriteRelationshipsResponse,
    ZedToken,
)
from galadril_vision.common.config import SpiceDBConnectorConfig
from galadril_vision.common.exceptions import TenantIsolationError
from galadril_vision.connectors.authz.spicedb import (
    AuthzTuple,
    SpiceDBWriter,
    canonical_spicedb_object_id,
)


@pytest.fixture
def spicedb_config() -> SpiceDBConnectorConfig:
    """Supplies the default local database connection profile."""
    return SpiceDBConnectorConfig(
        endpoint="spicedb:50051",
        token="secret_grpc_token",
        insecure=True,
        max_local_retries=3,
        base_retry_ms=100,
        max_retry_ms=1000,
    )


@pytest.mark.anyio
async def test_plaintext_channel_is_lazy_and_reused(
    spicedb_config: SpiceDBConnectorConfig,
) -> None:
    """Uses the configured local endpoint and reuses the established stub."""
    writer = SpiceDBWriter(cfg=spicedb_config)
    channel = object()
    write = AsyncMock(return_value=WriteRelationshipsResponse())
    client = MagicMock(WriteRelationships=write)
    relationship = AuthzTuple(
        "tenant_alpha", "raw:tenant_alpha/doc", "reader", "user:bob"
    )
    with (
        patch(
            "galadril_vision.connectors.authz.spicedb.grpc.aio.insecure_channel",
            return_value=channel,
        ) as insecure_channel,
        patch(
            "galadril_vision.connectors.authz.spicedb.PermissionsServiceStub",
            return_value=client,
        ) as client_type,
    ):
        assert await writer.write_relationships("tenant_alpha", []) is None
        insecure_channel.assert_not_called()
        write.assert_not_awaited()

        await writer.write_relationships("tenant_alpha", [relationship])
        await writer.write_relationships("tenant_alpha", [relationship])

    insecure_channel.assert_called_once_with("spicedb:50051")
    client_type.assert_called_once_with(channel)
    assert write.await_count == 2


@pytest.mark.anyio
async def test_production_channel_uses_tls_and_token_credentials(
    spicedb_config: SpiceDBConnectorConfig,
) -> None:
    """Keeps credentials on the TLS channel for remote writes."""
    spicedb_config.endpoint = "spicedb.production.internal:443"
    spicedb_config.insecure = False
    writer = SpiceDBWriter(cfg=spicedb_config)
    channel = object()
    tls_credentials = object()
    call_credentials = object()
    channel_credentials = object()
    write = AsyncMock(return_value=WriteRelationshipsResponse())
    client = MagicMock(WriteRelationships=write)
    with (
        patch(
            "galadril_vision.connectors.authz.spicedb.grpc.ssl_channel_credentials",
            return_value=tls_credentials,
        ) as tls,
        patch(
            "galadril_vision.connectors.authz.spicedb.grpc.access_token_call_credentials",
            return_value=call_credentials,
        ) as bearer,
        patch(
            "galadril_vision.connectors.authz.spicedb.grpc.composite_channel_credentials",
            return_value=channel_credentials,
        ) as composite,
        patch(
            "galadril_vision.connectors.authz.spicedb.grpc.aio.secure_channel",
            return_value=channel,
        ) as secure_channel,
        patch(
            "galadril_vision.connectors.authz.spicedb.PermissionsServiceStub",
            return_value=client,
        ) as client_type,
    ):
        await writer.write_relationships(
            "tenant_alpha",
            [
                AuthzTuple(
                    "tenant_alpha", "raw:tenant_alpha/doc", "reader", "user:bob"
                )
            ],
        )

    tls.assert_called_once_with()
    bearer.assert_called_once_with("secret_grpc_token")
    composite.assert_called_once_with(tls_credentials, call_credentials)
    secure_channel.assert_called_once_with(
        "spicedb.production.internal:443", channel_credentials
    )
    client_type.assert_called_once_with(channel)
    write.assert_awaited_once()


@pytest.mark.parametrize(
    ("resource", "relation", "message"),
    [
        ("invalid_plain_resource", "reader", "resource is missing object type"),
        ("123_invalid_type:id", "reader", "resource object type is invalid"),
        ("raw:", "reader", "resource object id is empty"),
        (
            "folder:tenant_alpha/doc",
            "reader",
            "Vision does not own this relationship category",
        ),
        (
            "raw:tenant_alpha/doc",
            "invalid-relation-name!",
            "relation is invalid",
        ),
        (
            "raw:tenant_beta/doc",
            "reader",
            "resource object id is not tenant scoped",
        ),
    ],
)
@pytest.mark.anyio
async def test_write_rejects_malformed_and_foreign_relationships_before_connecting(
    spicedb_config: SpiceDBConnectorConfig,
    resource: str,
    relation: str,
    message: str,
) -> None:
    """Rejects invalid relationship batches before opening a channel."""
    writer = SpiceDBWriter(cfg=spicedb_config)
    relationship = AuthzTuple("tenant_alpha", resource, relation, "user:bob")
    with (
        patch(
            "galadril_vision.connectors.authz.spicedb.grpc.aio.insecure_channel"
        ) as connect,
        pytest.raises(TenantIsolationError, match=message),
    ):
        await writer.write_relationships("tenant_alpha", [relationship])

    connect.assert_not_called()


@pytest.mark.parametrize(
    "subject",
    [
        "raw:tenant_alpha",
        "raw:tenant_alpha/",
        "raw:tenant_alphabet/report",
        "group:tenant_alpha/member",
        "raw:tenant_alpha/report#member",
    ],
)
@pytest.mark.anyio
async def test_source_reference_must_identify_a_raw_object_in_its_tenant(
    spicedb_config: SpiceDBConnectorConfig, subject: str
) -> None:
    """Reject unsupported source references before any transport call."""
    writer = SpiceDBWriter(cfg=spicedb_config)
    relationship = AuthzTuple(
        "tenant_alpha", "event:tenant_alpha/observation", "source", subject
    )
    with (
        patch(
            "galadril_vision.connectors.authz.spicedb.grpc.aio.insecure_channel"
        ) as connect,
        patch(
            "galadril_vision.connectors.authz.spicedb.PermissionsServiceStub"
        ),
        pytest.raises(TenantIsolationError, match="source relationship"),
    ):
        await writer.write_relationships("tenant_alpha", [relationship])

    connect.assert_not_called()


@pytest.mark.parametrize(
    ("resource", "resource_type", "resource_id"),
    [
        ("event:tenant_alpha/observation", "event", "tenant_alpha/observation"),
        (
            "entity_state:tenant_alpha:state",
            "entity_state",
            "tenant_alpha=3Astate",
        ),
    ],
)
@pytest.mark.anyio
async def test_valid_source_preserves_a_tenant_scoped_raw_reference(
    spicedb_config: SpiceDBConnectorConfig,
    resource: str,
    resource_type: str,
    resource_id: str,
) -> None:
    """Write the schema's distinct resource kinds and a raw source reference."""
    writer = SpiceDBWriter(cfg=spicedb_config)
    relationship = AuthzTuple(
        "tenant_alpha", resource, "source", "raw:tenant_alpha/docs/report.txt"
    )
    write = AsyncMock(return_value=WriteRelationshipsResponse())
    with (
        patch(
            "galadril_vision.connectors.authz.spicedb.grpc.aio.insecure_channel"
        ),
        patch(
            "galadril_vision.connectors.authz.spicedb.PermissionsServiceStub",
            return_value=MagicMock(WriteRelationships=write),
        ),
    ):
        await writer.write_relationships("tenant_alpha", [relationship])

    write.assert_awaited_once_with(
        WriteRelationshipsRequest(
            updates=[
                RelationshipUpdate(
                    operation=RelationshipUpdate.Operation.OPERATION_TOUCH,
                    relationship=Relationship(
                        resource=ObjectReference(
                            object_type=resource_type, object_id=resource_id
                        ),
                        relation="source",
                        subject=SubjectReference(
                            object=ObjectReference(
                                object_type="raw",
                                object_id="tenant_alpha/docs/report=2Etxt",
                            ),
                        ),
                    ),
                ),
            ],
        ),
        metadata=(("authorization", "Bearer secret_grpc_token"),),
    )


def test_spicedb_object_ids_escape_unsupported_bytes_without_collisions() -> (
    None
):
    """Keeps arbitrary storage keys valid and injective at the SpiceDB edge."""
    assert (
        canonical_spicedb_object_id("tenant/raw/report.txt")
        == "tenant/raw/report=2Etxt"
    )
    assert (
        canonical_spicedb_object_id("tenant/raw/report=2Etxt")
        == "tenant/raw/report=3D2Etxt"
    )
    assert (
        canonical_spicedb_object_id("tenant/topic:record")
        == "tenant/topic=3Arecord"
    )


@pytest.mark.anyio
async def test_write_encodes_relationships_and_returns_the_revision_token(
    spicedb_config: SpiceDBConnectorConfig,
) -> None:
    """Verifies scoped protobuf references, subject fallback and the bearer metadata."""
    writer = SpiceDBWriter(
        cfg=spicedb_config, subject_normalization_type="user"
    )
    relationships = [
        AuthzTuple(
            "tenant_alpha",
            "raw:tenant_alpha/report.txt",
            "owner",
            "group:editors#member",
        ),
        AuthzTuple(
            "tenant_alpha", "raw:tenant_alpha/report.txt", "reader", "bob"
        ),
    ]
    write = AsyncMock(
        return_value=WriteRelationshipsResponse(
            written_at=ZedToken(token="revision")
        )
    )
    client = MagicMock(WriteRelationships=write)
    with (
        patch(
            "galadril_vision.connectors.authz.spicedb.grpc.aio.insecure_channel"
        ),
        patch(
            "galadril_vision.connectors.authz.spicedb.PermissionsServiceStub",
            return_value=client,
        ),
    ):
        token = await writer.write_relationships("tenant_alpha", relationships)

    assert token == "revision"
    resource = ObjectReference(
        object_type="raw", object_id="tenant_alpha/report=2Etxt"
    )
    write.assert_awaited_once_with(
        WriteRelationshipsRequest(
            updates=[
                RelationshipUpdate(
                    operation=RelationshipUpdate.Operation.OPERATION_TOUCH,
                    relationship=Relationship(
                        resource=resource,
                        relation="owner",
                        subject=SubjectReference(
                            object=ObjectReference(
                                object_type="group", object_id="editors"
                            ),
                            optional_relation="member",
                        ),
                    ),
                ),
                RelationshipUpdate(
                    operation=RelationshipUpdate.Operation.OPERATION_TOUCH,
                    relationship=Relationship(
                        resource=resource,
                        relation="reader",
                        subject=SubjectReference(
                            object=ObjectReference(
                                object_type="user", object_id="bob"
                            ),
                        ),
                    ),
                ),
            ],
        ),
        metadata=(("authorization", "Bearer secret_grpc_token"),),
    )


@pytest.fixture
def anyio_backend() -> str:
    """Runs async contracts on the production asyncio backend."""
    return "asyncio"


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "--import-mode=importlib"]))
