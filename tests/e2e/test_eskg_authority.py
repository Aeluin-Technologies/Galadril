"""Exercise event projection and revocation against the isolated Gateway stack."""

import psycopg
import pytest
from assertions import eventually, require_mapping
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
from gateway_scenario import (
    GatewayScenario,
    gateway_scenario,
    require_nonempty_string_field,
    revoke_fixture_admin,
)

pytestmark = pytest.mark.anyio
_OTHER = "isolated_e2e_tenant"
_KIND = "authority_probe"
_TARGET = "restricted"
_GRANT = RelationshipSpec(
    "event", f"{TENANT_ID}/{_TARGET}", "reader", "user", OUTSIDER_ID
)
_QUERY = """
query Observe($kind:String!, $after:String) {
    all: searchEvents(eventType:$kind, limit:10) { ...Event }
    top: searchEvents(eventType:$kind, limit:1) { ...Event }
    page: structuredSearchPage(input:{eventType:$kind, limit:1}, after:$after) {
        items { ...Event }
        after
        navigation { id }
    }
}
fragment Event on GlobalSearchHit { kind eventId eventType eventTimeMs payload }
"""


@pytest.fixture
def anyio_backend() -> str:
    """Use the same event loop for the identity and permission clients."""
    return "asyncio"


async def _insert(tenant: str, event: str, second: int, marker: str) -> None:
    async with await psycopg.AsyncConnection.connect(POSTGRES_DSN) as db:
        await db.execute(
            """INSERT INTO eskg_events(tenant_id,event_id,event_type,event_time,properties)
               VALUES (%s,%s,%s,to_timestamp(%s),jsonb_build_object('marker',%s::text))""",
            (tenant, event, _KIND, second, marker),
        )


async def _correct() -> None:
    async with await psycopg.AsyncConnection.connect(POSTGRES_DSN) as db:
        result = await db.execute(
            """UPDATE eskg_events SET properties=jsonb_build_object('marker','corrected')
               WHERE tenant_id=%s AND event_id=%s AND properties->>'marker'='initial'""",
            (TENANT_ID, _TARGET),
        )
        assert result.rowcount == 1


async def _observe(
    scenario: GatewayScenario, token: str, after: str | None = None
) -> dict[str, object]:
    return await scenario.gateway.execute(
        token, _QUERY, {"kind": _KIND, "after": after}
    )


def _event(event: str, second: int, marker: str) -> dict[str, object]:
    return {
        "kind": "event",
        "eventId": event,
        "eventType": _KIND,
        "eventTimeMs": second * 1000,
        "payload": '{"marker":"' + marker + '"}',
    }


async def _require_access(scenario: GatewayScenario, expected: bool) -> None:
    assert (
        await scenario.spicedb.allowed(
            resource_type="event",
            resource_id=_GRANT.resource_id,
            permission="view",
            user_id=OUTSIDER_ID,
        )
        is expected
    )


async def _controls(scenario: GatewayScenario) -> None:
    await revoke_fixture_admin(scenario)
    for user in (UPLOADER_ID, OUTSIDER_ID):
        assert not await scenario.spicedb.allowed(
            resource_type="tenant",
            resource_id=TENANT_ID,
            permission="manage",
            user_id=user,
        )
    await scenario.spicedb.touch(
        RelationshipSpec("tenant", _OTHER, "member", "user", UPLOADER_ID),
        RelationshipSpec(
            "event", f"{_OTHER}/{_TARGET}", "parent", "tenant", _OTHER
        ),
        RelationshipSpec(
            "event", f"{_OTHER}/{_TARGET}", "reader", "user", UPLOADER_ID
        ),
        RelationshipSpec(
            "event", _GRANT.resource_id, "parent", "tenant", TENANT_ID
        ),
        RelationshipSpec(
            "event", _GRANT.resource_id, "reader", "user", UPLOADER_ID
        ),
    )
    await _insert(_OTHER, _TARGET, 1700000003, "foreign")
    for event, second in (("first", 1700000002), ("last", 1700000001)):
        key = f"{TENANT_ID}/{event}"
        await scenario.spicedb.touch(
            RelationshipSpec("event", key, "parent", "tenant", TENANT_ID),
            RelationshipSpec("event", key, "reader", "user", OUTSIDER_ID),
            RelationshipSpec("event", key, "reader", "user", UPLOADER_ID),
        )
        await _insert(TENANT_ID, event, second, event)


async def _check_state_prefix(scenario: GatewayScenario) -> None:
    """Revoke just the state at a transition to still-readable events."""
    state_id = "history-probe"
    key = f"{TENANT_ID}/{state_id}"
    grant = RelationshipSpec("entity_state", key, "reader", "user", OUTSIDER_ID)
    await scenario.spicedb.touch(
        RelationshipSpec("entity_state", key, "parent", "tenant", TENANT_ID),
        grant,
    )
    async with await psycopg.AsyncConnection.connect(POSTGRES_DSN) as db:
        await db.execute(
            """INSERT INTO entity_states
               (tenant_id,entity_id,event_id,state_type,state_value,event_time)
               VALUES (%s,%s,'first','profile',jsonb_build_object('event_id','first'),
                       to_timestamp(1700000002))""",
            (TENANT_ID, state_id),
        )

    async def page(after: str | None = None) -> dict[str, object]:
        data = await scenario.gateway.execute(
            scenario.outsider_token,
            """query Resume($id:String!, $kind:String!, $after:String) {
                structuredSearchPage(
                    input:{entityId:$id, eventType:$kind, limit:1}, after:$after
                ) { items { kind entityId eventId } after }
            }""",
            {"id": state_id, "kind": _KIND, "after": after},
        )
        return require_mapping(data["structuredSearchPage"], "state page")

    first = await page()
    assert first["items"] == [
        {"kind": "entity_state", "entityId": state_id, "eventId": None}
    ]
    cursor = require_nonempty_string_field(first, "after")
    next_page = await page(cursor)
    assert next_page["items"] == [
        {"kind": "event", "entityId": None, "eventId": _TARGET}
    ]
    await scenario.spicedb.delete(grant)
    assert not await scenario.spicedb.allowed(
        resource_type="entity_state",
        resource_id=key,
        permission="view",
        user_id=OUTSIDER_ID,
    )
    with pytest.raises(GraphQLOperationError) as changed:
        await page(cursor)
    assert changed.value.status_code == 200
    (error,) = changed.value.errors
    assert error["path"] == ["structuredSearchPage"]
    assert error["message"] == "Search results changed, restart search"
    assert (await page())["items"] == next_page["items"]
    await scenario.spicedb.touch(grant)
    assert await page(cursor) == next_page


async def test_live_event_visibility() -> None:
    """Hold visible data constant across hidden insert, correction and revocation."""
    async with gateway_scenario(tenant_aliases=(_OTHER,)) as scenario:
        await scenario.environment.prepare_vision_database()
        await eventually(
            vision_database_ready,
            timeout_seconds=180,
            description="Vision event schema",
        )
        await _controls(scenario)
        reader = scenario.outsider_token
        foreign = authenticated_token(UPLOADER_ID, tenant_id=_OTHER)
        other = await _observe(scenario, foreign)
        assert other["all"] == [_event(_TARGET, 1700000003, "foreign")]
        first = _event("first", 1700000002, "first")
        last = _event("last", 1700000001, "last")
        before = await _observe(scenario, reader)
        page = require_mapping(before["page"], "first page")
        cursor = require_nonempty_string_field(page, "after")
        assert before["all"] == [first, last]
        assert before["top"] == page["items"] == [first]
        tail = await _observe(scenario, reader, cursor)
        assert tail["page"] == {
            "items": [last],
            "after": None,
            "navigation": [],
        }

        await _insert(TENANT_ID, _TARGET, 1700000003, "initial")
        await _require_access(scenario, False)
        initial = await _observe(scenario, scenario.uploader_token)
        assert initial["all"] == [
            _event(_TARGET, 1700000003, "initial"),
            first,
            last,
        ]
        hidden = await _observe(scenario, reader)
        assert hidden["all"] == before["all"]
        assert await _observe(scenario, foreign) == other

        await _correct()
        amended = await _observe(scenario, scenario.uploader_token)
        target = _event(_TARGET, 1700000003, "corrected")
        assert amended["all"] == [target, first, last]
        corrected = await _observe(scenario, reader)
        assert corrected["all"] == before["all"]
        assert await _observe(scenario, foreign) == other

        await scenario.spicedb.touch(_GRANT)
        await _require_access(scenario, True)
        shared = await _observe(scenario, reader)
        assert shared["all"] == amended["all"]
        assert shared["top"] == [target]
        shared_page = require_mapping(shared["page"], "shared page")
        assert shared_page["items"] == [target]
        shared_cursor = require_nonempty_string_field(shared_page, "after")
        await scenario.spicedb.delete(_GRANT)
        await _require_access(scenario, False)
        revoked = await _observe(scenario, reader)
        assert revoked["all"] == before["all"]
        assert await _observe(scenario, scenario.uploader_token) == amended
        assert await _observe(scenario, foreign) == other
        resumed = await _observe(scenario, reader, cursor)
        await scenario.spicedb.touch(_GRANT)
        await _require_access(scenario, True)
        assert await _observe(scenario, reader) == shared

        pending = RelationshipSpec(
            "event", f"{TENANT_ID}/first", "reader", "user", OUTSIDER_ID
        )
        prior = await _observe(scenario, reader, shared_cursor)
        assert require_mapping(prior["page"], "pending page")["items"] == [
            first
        ]
        await scenario.spicedb.delete(pending)
        assert not await scenario.spicedb.allowed(
            resource_type="event",
            resource_id=pending.resource_id,
            permission="view",
            user_id=OUTSIDER_ID,
        )
        replay = await _observe(scenario, reader, shared_cursor)
        assert replay["all"] == [target, last]
        assert replay["page"] == tail["page"]
        await scenario.spicedb.touch(pending)
        assert await _observe(scenario, reader, shared_cursor) == prior

        differences = [
            (stage, field)
            for stage, actual, expected in (
                ("insert", hidden, before),
                ("correction", corrected, before),
                ("revocation", revoked, before),
                ("continuation", resumed, tail),
            )
            for field in expected
            if actual[field] != expected[field]
        ]
        assert not differences, differences
        await _check_state_prefix(scenario)


if __name__ == "__main__":
    raise SystemExit(
        pytest.main([__file__, "--import-mode=importlib", "--capture=no"])
    )
