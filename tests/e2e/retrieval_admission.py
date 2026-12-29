"""Separate admission to the personal library from document visibility."""

from contextlib import AsyncExitStack

import authentication
import psycopg
from assertions import require_json_object, require_mapping, require_sequence
from clients import (
    POSTGRES_DSN,
    TENANT_ID,
    UPLOADER_ID,
    GatewayClient,
    RelationshipSpec,
    SpiceDBProbe,
    authenticated_token,
)

_READER = "e2e-sales-reader"
_ONTOLOGY = "galadril.ingestion"
_SEARCH = "query($input:DocumentSearchInput!){documentSearch(input:$input){hits{sourceId}}}"


def _resource(instance: str) -> str:
    return "-".join(
        part.encode().hex()
        for part in (TENANT_ID, _ONTOLOGY, "LibraryDocument", instance)
    )


_SCHEMA = _resource("__schema")
_LIBRARY = _resource("ingestion:library")
_GRANTS = (
    RelationshipSpec(
        "ontology", f"{TENANT_ID}/{_ONTOLOGY}", "reader", "user", _READER
    ),
    RelationshipSpec(
        "gol_resource", _SCHEMA, "metadata_readers", "user", _READER
    ),
    RelationshipSpec(
        "raw", f"{TENANT_ID}/ingestion/library", "reader", "user", _READER
    ),
    RelationshipSpec("gol_resource", _LIBRARY, "readers", "user", _READER),
)


async def _check_grants(authority: SpiceDBProbe, enabled: bool) -> None:
    """Check individual relations too, since an incomplete set can mask one."""
    for grant in _GRANTS:
        if (
            await authority.allowed(
                resource_type=grant.resource_type,
                resource_id=grant.resource_id,
                permission=grant.relation,
                user_id=_READER,
            )
            != enabled
        ):
            raise AssertionError("Unexpected reader relation")
    for resource, permission, expected in (
        (_SCHEMA, "describe", enabled),
        (_LIBRARY, "read", enabled),
        (_LIBRARY, "transfer", enabled),
        (_LIBRARY, "write", False),
    ):
        assert (
            await authority.allowed(
                resource_type="gol_resource",
                resource_id=resource,
                permission=permission,
                user_id=_READER,
            )
            == expected
        )


async def _clearance_absent() -> None:
    async with await psycopg.AsyncConnection.connect(POSTGRES_DSN) as db:
        cursor = await db.execute(
            "SELECT 1 FROM iam_ifc_clearances WHERE tenant_id=%s AND user_id=%s",
            (TENANT_ID, _READER),
        )
        if await cursor.fetchone() is not None:
            raise AssertionError("Unexpected reader clearance")


async def _serialize_reader(
    db: psycopg.AsyncConnection[tuple[object, ...]],
) -> None:
    """Wait for a possibly unacknowledged grant transaction to finish.

    Both mutations take the same transaction lock before their statement.
    The separate DELETE needs a new snapshot after the wait. Lock timeout
    is a fixture failure and requires disposal, never an authorization.
    """
    await db.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
    await db.execute("SET LOCAL lock_timeout = '15s'")
    await db.execute(
        "SELECT pg_advisory_xact_lock(hashtext(%s), hashtext(%s))",
        (TENANT_ID, _READER),
    )


async def _revoke_public(acknowledged: bool) -> None:
    """Remove only the disposable reader's exact Public row after a possible commit."""
    async with await psycopg.AsyncConnection.connect(POSTGRES_DSN) as db:
        await _serialize_reader(db)
        cursor = await db.execute(
            "DELETE FROM iam_ifc_clearances WHERE tenant_id=%s AND user_id=%s AND classification=0 AND compartments=ARRAY[]::TEXT[]",
            (TENANT_ID, _READER),
        )
        if cursor.rowcount != 1 and (acknowledged or cursor.rowcount != 0):
            raise AssertionError("Unexpected reader clearance count")
    await _clearance_absent()


async def _grant_public(cleanup: AsyncExitStack) -> None:
    """Arm compensation after successful insertion and before commit.

    A conflicting insert must never register removal. After a successful
    statement the commit response can be lost. Only this fixture owns the
    reader until teardown, including on an ambiguous acknowledgement.
    """
    acknowledged = False

    async def compensate() -> None:
        await _revoke_public(acknowledged)

    async with await psycopg.AsyncConnection.connect(POSTGRES_DSN) as db:
        await _serialize_reader(db)
        cursor = await db.execute(
            "INSERT INTO iam_ifc_clearances (tenant_id, user_id, classification, compartments) VALUES (%s, %s, 0, ARRAY[]::TEXT[])",
            (TENANT_ID, _READER),
        )
        if cursor.rowcount != 1:
            raise AssertionError("Expected one new reader clearance")
        cleanup.push_async_callback(compensate)
    acknowledged = True


async def check_scoped_search(
    gateway: GatewayClient,
    authority: SpiceDBProbe,
    query: str,
    source_ids: list[str],
) -> None:
    """Admit only the fixture reader, then require zero foreign hits.

    The reader must be newly created in this isolated tenant. Library read
    also grants transfer on its GOL resource. Neither grants file ownership.
    """
    payload: dict[str, object] = {
        "input": {"query": query, "mode": "hipporag2", "fileIds": source_ids}
    }

    # Both the empirical pipeline and retrieval scoring can outlast the session.
    reader = await authentication.login_user(_READER)

    async def search(token: str) -> dict[str, object]:
        response = await gateway.request(token, _SEARCH, payload)
        if response.status_code != 200:
            raise AssertionError("Unexpected search status")
        return require_json_object(response.content, "scoped search")

    async def admitted(token: str) -> dict[str, object]:
        body = await search(token)
        if "errors" in body:
            raise AssertionError("Unexpected search error")
        return require_mapping(body.get("data"), "search data")

    async def owner() -> None:
        data = await admitted(authenticated_token(UPLOADER_ID))
        page = require_mapping(data.get("documentSearch"), "owner search")
        hits = require_sequence(page.get("hits"), "owner hits")
        if not hits or not all(
            require_mapping(hit, "owner hit").get("sourceId") in source_ids
            for hit in hits
        ):
            raise AssertionError("Owner control failed")

    async def refused(code: str) -> None:
        body = await search(reader)
        (failure,) = require_sequence(body.get("errors"), "field errors")
        field = require_mapping(failure, "field error")
        assert field.get("path") == ["documentSearch"]
        if (
            require_mapping(field.get("extensions"), "extensions").get("code")
            != code
        ):
            raise AssertionError("Unexpected admission code")
        data = body.get("data")
        if (
            data is not None
            and require_mapping(data, "search").get("documentSearch")
            is not None
        ):
            raise AssertionError("Refusal returned a page")

    async def empty() -> None:
        data = await admitted(reader)
        if (
            require_mapping(data.get("documentSearch"), "scoped search").get(
                "hits"
            )
            != []
        ):
            raise AssertionError("Expected zero foreign hits")

    await owner()
    await _clearance_absent()
    await _check_grants(authority, False)
    await refused("REQUEST_FAILED")
    async with AsyncExitStack() as public:
        await _grant_public(public)
        await refused("DESTINATION_UNAVAILABLE")
        async with AsyncExitStack() as grants:
            grants.push_async_callback(_check_grants, authority, False)
            for grant in _GRANTS:
                grants.push_async_callback(authority.delete, grant)
            await authority.touch(*_GRANTS)
            await _check_grants(authority, True)
            await empty()
            await public.aclose()
            await refused("REQUEST_FAILED")
            await _grant_public(public)
            await empty()
        await refused("DESTINATION_UNAVAILABLE")
    await _clearance_absent()
    await refused("REQUEST_FAILED")
    await owner()
