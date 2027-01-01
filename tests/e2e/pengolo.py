"""Checks Pengolo privacy and detached execution against the deployed services."""

import base64
import json
import uuid
from collections.abc import Mapping, Sequence

import httpx
import psycopg
from assertions import (
    eventually,
    require_json_object,
    require_mapping,
    require_sequence,
)
from clients import (
    OUTSIDER_ID,
    POSTGRES_DSN,
    TENANT_ID,
    UPLOADER_ID,
    DerivedPipelineState,
    GatewayClient,
    GraphQLOperationError,
    authenticated_token,
    gateway_tls_context,
    read_causal_cohort,
)
from pengolo_browser import exercise_pengolo_browser
from pengolo_library import (
    execute_pengolo_mutation,
    execute_pengolo_object_mutation,
    pengolo_mutation_document,
    upload_pengolo_file,
)

PENGOLO_DENIAL_TENANTS = ("isolated_e2e_tenant", "other_tenant")

# Shared requests still need detached Scribe execution after the send acknowledgement.
_SHARED_GENERATION_TIMEOUT_SECONDS = 180.0


def _pengolo_object(value: object) -> dict[str, object]:
    return require_mapping(value, "Pengolo object")


def _text(value: Mapping[str, object], key: str) -> str:
    result = value.get(key)
    assert isinstance(result, str) and result, f"Pengolo {key} must be text"
    return result


async def _denied(
    gateway: GatewayClient,
    field: str,
    value: Mapping[str, object],
    *,
    actor: str = UPLOADER_ID,
    tenant: str = TENANT_ID,
) -> None:
    result = await gateway.request(
        authenticated_token(actor, tenant_id=tenant),
        pengolo_mutation_document(field),
        {"input": value},
    )
    assert result.status_code == 200
    errors = require_sequence(
        require_json_object(result.content, "GraphQL denial").get("errors"),
        "errors",
    )
    assert len(errors) == 1
    error = require_mapping(errors[0], "denied field")
    assert error.get("path") == [field]
    assert (
        require_mapping(error.get("extensions"), "error code").get("code")
        == "REQUEST_FAILED"
    )


async def require_invalid_pengolo_input(
    gateway: GatewayClient,
    field: str,
    value: Mapping[str, object],
    unknown_field: str,
) -> None:
    """Requires schema rejection rather than accepting an unrelated denial."""
    response = await gateway.request(
        authenticated_token(UPLOADER_ID),
        pengolo_mutation_document(field),
        {"input": value},
    )
    assert response.status_code == 400
    payload = require_json_object(
        response.content, "GraphQL validation response"
    )
    assert payload.get("data") is None
    errors = require_sequence(payload.get("errors"), "validation errors")
    assert len(errors) == 1
    message = require_mapping(errors[0], "validation error").get("message")
    assert isinstance(message, str)
    assert f'In field "{unknown_field}": Unknown field' in message


async def read_pengolo_events(
    gateway: GatewayClient,
    identifier: str,
    *,
    actor: str = UPLOADER_ID,
    tenant: str = TENANT_ID,
    temporary: bool = False,
    after: int = 0,
) -> dict[str, object]:
    """Read bounded replay pages using the initiating tenant and actor."""
    token = authenticated_token(actor, tenant_id=tenant)
    events: list[object] = []
    for _ in range(64):
        result = await gateway.execute(
            token,
            "query Events($id:String!, $after:Int!, $temporary:Boolean!) { pengoloEvents(generationId:$id, after:$after, temporary:$temporary) { generationId status events { sequence kind content } message { id role text fileIds status } chatRevision chatUpdatedAt } }",
            {"id": identifier, "after": after, "temporary": temporary},
        )
        page = _pengolo_object(result.get("pengoloEvents"))
        batch = require_sequence(page.get("events"), "Pengolo events")
        events.extend(batch)
        if len(batch) < 64 or page.get("status") in (
            "completed",
            "failed",
            "cancelled",
        ):
            return {**page, "events": events}
        sequence = require_mapping(batch[-1], "last Pengolo event").get(
            "sequence"
        )
        assert type(sequence) is int and sequence > after, (
            "Pengolo cursor did not advance"
        )
        after = sequence
    raise AssertionError(
        "Pengolo event history exceeds the bounded replay limit"
    )


class GenerationFailure(RuntimeError):
    """A terminal generation cannot recover through further polling."""


async def completed_pengolo_generation(
    gateway: GatewayClient,
    identifier: str,
    *,
    actor: str = UPLOADER_ID,
    temporary: bool = False,
) -> dict[str, object]:
    """Return completed output and distinguish pending from terminal failure."""
    page = await read_pengolo_events(
        gateway, identifier, actor=actor, temporary=temporary
    )
    status = page.get("status")
    if status == "completed":
        return page
    count = len(require_sequence(page.get("events"), "Pengolo events"))
    if status in ("failed", "cancelled"):
        raise GenerationFailure(
            f"Pengolo generation {status} after {count} events"
        )
    if status in ("pending", "running"):
        raise RuntimeError(f"Pengolo generation {status}, events={count}")
    raise GenerationFailure("Pengolo returned an unknown generation status")


def _generation_answer(events: Sequence[object]) -> dict[str, object]:
    fragments: list[str] = []
    for item in events:
        event = require_mapping(item, "Pengolo event")
        if event.get("kind") == "content":
            content = event.get("content")
            assert isinstance(content, str), "Pengolo content must be text"
            fragments.append(content)
    return require_json_object("".join(fragments), "Pengolo generation answer")


def require_graph_unavailable(page: Mapping[str, object]) -> bool | None:
    """Requires graceful recovery without forwarding denied graph evidence."""
    assert page.get("status") not in ("failed", "cancelled"), (
        "An unavailable graph must not abort the conversation"
    )
    if page.get("status") != "completed":
        return None
    events = [
        require_mapping(event, "event")
        for event in require_sequence(page.get("events"), "events")
    ]
    assert any(
        event.get("kind") == "activity"
        and require_json_object(_text(event, "content"), "Pengolo activity")
        == {"type": "warning", "source": "graph"}
        for event in events
    ), "An unavailable private graph must produce an explicit warning"
    answer = _generation_answer(events)
    fixture = require_mapping(answer.get("_fixture"), "model evidence receipt")
    assert fixture.get("graph_context_received") is False, (
        "Project membership must not grant private graph access"
    )
    return True


async def _exercise_project_permissions(
    gateway: GatewayClient, administrator_token: str
) -> None:
    """Checks typed project edits against inherited access and stale revisions."""
    staff, lead = "pengolo_staff", "pengolo_lead"
    await gateway.execute(
        administrator_token,
        'mutation { administration { staff:createRole(roleName:"pengolo_staff") lead:createRole(roleName:"pengolo_lead") } }',
    )
    await gateway.execute(
        administrator_token,
        'mutation { administration { setRoleParent(roleName:"pengolo_staff",parentRoleName:"pengolo_lead",enabled:true) } }',
    )
    for user, role in ((UPLOADER_ID, staff), (OUTSIDER_ID, lead)):
        await gateway.execute(
            administrator_token,
            "mutation Assign($user:String!,$role:String!) { administration { assignRoleToUser(userId:$user,roleName:$role) } }",
            {"user": user, "role": role},
        )
    settings: dict[str, object] = {
        "name": "Hierarchy protected project",
        "icon": "📁",
        "color": "#d97706",
        "shared": True,
        "roles": [staff, "pengolo_reader"],
        "contextMode": "project",
    }
    identity_before = await gateway.execute(
        authenticated_token(UPLOADER_ID),
        "query { pengoloIdentity { version } }",
    )
    project = await execute_pengolo_object_mutation(
        gateway, "savePengoloProject", settings
    )
    settings.update(id=_text(project, "id"), revision=project.get("revision"))
    identity_after = await gateway.execute(
        authenticated_token(UPLOADER_ID),
        "query { pengoloIdentity { version } }",
    )
    assert identity_after == identity_before, (
        "Owned project creation must preserve drafts"
    )
    await _denied(
        gateway,
        "savePengoloProject",
        {**settings, "roles": ["pengolo_reader"]},
    )
    await _denied(gateway, "savePengoloProject", settings, actor=OUTSIDER_ID)
    renamed = await execute_pengolo_object_mutation(
        gateway,
        "savePengoloProject",
        {**settings, "name": "Renamed investigation"},
    )
    await _denied(gateway, "savePengoloProject", settings)
    promoted = await execute_pengolo_object_mutation(
        gateway,
        "savePengoloProject",
        {**settings, "revision": renamed.get("revision"), "roles": [lead]},
    )
    assert _pengolo_object(promoted.get("data")).get("roles") == [lead]
    visible = await gateway.execute(
        authenticated_token(OUTSIDER_ID), "query { pengoloProjects { id } }"
    )
    assert any(
        require_mapping(item, "project").get("id") == project.get("id")
        for item in require_sequence(visible.get("pengoloProjects"), "projects")
    )

    deletion = {
        "id": _text(promoted, "id"),
        "revision": promoted.get("revision"),
    }
    await _denied(gateway, "deletePengoloProject", deletion, actor=OUTSIDER_ID)
    await _denied(
        gateway, "deletePengoloProject", deletion, tenant="other_tenant"
    )
    await _denied(
        gateway,
        "deletePengoloProject",
        {**deletion, "revision": project.get("revision")},
    )
    assert (
        await execute_pengolo_mutation(
            gateway, "deletePengoloProject", deletion
        )
        is True
    )
    for actor in (UPLOADER_ID, OUTSIDER_ID):
        remaining = await gateway.execute(
            authenticated_token(actor), "query { pengoloProjects { id } }"
        )
        assert all(
            require_mapping(item, "project").get("id") != deletion["id"]
            for item in require_sequence(
                remaining.get("pengoloProjects"), "projects"
            )
        )
    await _denied(gateway, "deletePengoloProject", deletion)
    await _denied(
        gateway,
        "savePengoloProject",
        {**settings, "revision": promoted.get("revision"), "roles": [lead]},
    )


async def _exercise_private_specialist_send(gateway: GatewayClient) -> None:
    """Cross the public send boundary; catalog tests alone cannot prove selection works."""
    available = await gateway.execute(
        authenticated_token(UPLOADER_ID),
        "query { pengoloAgents { id data { skillIds } } }",
    )
    agents = require_sequence(available.get("pengoloAgents"), "specialists")
    specialists = [
        _pengolo_object(item)
        for item in agents
        if "contentieux_administratif.skill.jurisprudence"
        in require_sequence(
            _pengolo_object(_pengolo_object(item).get("data")).get("skillIds"),
            "skills",
        )
    ]
    assert specialists, "Expected the explicitly installed research specialist"
    specialist = specialists[0]
    project = await execute_pengolo_object_mutation(
        gateway,
        "savePengoloProject",
        {
            "name": "Private specialist regression",
            "icon": "folder",
            "color": "#d97706",
            "shared": False,
            "roles": [],
            "contextMode": "project",
            "executionContext": "contentieux_administratif.administratif",
        },
    )
    result = await execute_pengolo_object_mutation(
        gateway,
        "sendPengolo",
        {
            "idempotencyKey": str(uuid.uuid4()),
            "projectId": _text(project, "id"),
            "agentIds": [_text(specialist, "id")],
            "modelAlias": "fixture",
            "prompt": json.dumps(
                {
                    "entity_id": "unused",
                    "causal_entity_id": "unused",
                    "question": "Synthetic private attachment lookup",
                    "library": True,
                    "pengolo": True,
                }
            ),
        },
    )
    generation = _text(_pengolo_object(result.get("generation")), "id")
    await eventually(
        lambda: completed_pengolo_generation(gateway, generation),
        timeout_seconds=60,
        description="private specialist with a delegated MCP selected",
        abort_on=(GenerationFailure,),
    )


async def exercise_pengolo(
    gateway: GatewayClient,
    state: DerivedPipelineState,
    *,
    administrator: str,
    measured: bool = False,
) -> None:
    """Uses real auth, roles, S3, PostgreSQL and Scribe without provider credentials."""
    await _exercise_private_specialist_send(gateway)
    token = authenticated_token(UPLOADER_ID)
    preference_query = "query { pengoloPreferences { revision instructions } }"
    current_preferences = require_mapping(
        (await gateway.execute(token, preference_query)).get(
            "pengoloPreferences"
        ),
        "personal preferences",
    )
    saved_preferences = await execute_pengolo_object_mutation(
        gateway,
        "updatePengoloPreferences",
        {
            "revision": current_preferences["revision"],
            "instructions": "Use concise, factual language.",
        },
    )
    outsider_preferences = await gateway.execute(
        authenticated_token(OUTSIDER_ID), preference_query
    )
    assert outsider_preferences.get("pengoloPreferences") == {
        "revision": 0,
        "instructions": "",
    }
    await _denied(
        gateway,
        "updatePengoloPreferences",
        {
            "revision": current_preferences["revision"],
            "instructions": "stale overwrite",
        },
    )
    await require_invalid_pengolo_input(
        gateway,
        "updatePengoloPreferences",
        {
            "revision": saved_preferences["revision"],
            "instructions": "",
            "owner": OUTSIDER_ID,
        },
        "owner",
    )
    final_preferences = await execute_pengolo_object_mutation(
        gateway,
        "updatePengoloPreferences",
        {"revision": saved_preferences["revision"], "instructions": ""},
    )
    profile_query = "query { pengoloDocumentProfile { revision firstName lastName address email } }"
    profile_fields = {
        "firstName": "Camille",
        "lastName": "Fixture",
        "address": "10 rue Exemple",
        "email": "camille@example.test",
    }
    revision = final_preferences["revision"]
    assert isinstance(revision, (int, float))
    assert (
        await execute_pengolo_mutation(
            gateway,
            "savePengoloDocumentProfile",
            {"revision": revision, **profile_fields},
        )
        is True
    )
    assert (await gateway.execute(token, profile_query))[
        "pengoloDocumentProfile"
    ] == {
        "revision": revision + 1,
        **profile_fields,
    }
    outsider = await gateway.execute(
        authenticated_token(OUTSIDER_ID), profile_query
    )
    assert outsider["pengoloDocumentProfile"] == {
        "revision": 0,
        **dict.fromkeys(profile_fields, ""),
    }
    administrator_token = authenticated_token(administrator)
    result = await gateway.execute(
        token,
        "query { pengoloModels { models { alias reasoningEfforts } } pengoloOpenai { enabled connected accounts { id } } }",
    )
    assert result.get("pengoloOpenai") == {
        "enabled": False,
        "connected": False,
        "accounts": [],
    }
    models = require_sequence(
        require_mapping(result.get("pengoloModels"), "catalogue").get("models"),
        "models",
    )
    assert models == [{"alias": "fixture", "reasoningEfforts": ["medium"]}]
    project = await execute_pengolo_object_mutation(
        gateway,
        "savePengoloProject",
        {
            "name": "Operations",
            "icon": "📊",
            "color": "#d97706",
            "shared": False,
            "roles": [],
            "contextMode": "project",
        },
    )
    project_id = _text(project, "id")
    personal = await upload_pengolo_file(gateway)
    await _denied(
        gateway,
        "pengoloDownload",
        {"id": _text(personal, "id")},
        actor=OUTSIDER_ID,
    )
    await _denied(
        gateway,
        "beginPengoloUpload",
        {
            "name": "evidence.txt",
            "mime": "text/plain",
            "size": 10,
            "checksum": base64.b64encode(bytes(32)).decode(),
            "projectId": project_id,
        },
        actor=OUTSIDER_ID,
    )
    await _denied(
        gateway,
        "savePengoloProject",
        {
            "name": "Unsafe",
            "icon": "📊",
            "color": "#d97706",
            "shared": True,
            "roles": ["reader"],
            "contextMode": "personal",
        },
    )
    for tenant in PENGOLO_DENIAL_TENANTS:
        await _denied(
            gateway,
            "pengoloDownload",
            {"id": _text(personal, "id")},
            tenant=tenant,
        )
        await _denied(
            gateway,
            "deletePengoloFile",
            {"id": _text(personal, "id")},
            tenant=tenant,
        )
    duplicate = await upload_pengolo_file(gateway)
    assert _text(duplicate, "id") != _text(personal, "id")
    assert (
        _pengolo_object(duplicate.get("data")).get("name") == "evidence (1).txt"
    )
    assert (
        await execute_pengolo_object_mutation(
            gateway, "finishPengoloUpload", {"id": _text(duplicate, "id")}
        )
        == duplicate
    )
    project_file = await upload_pengolo_file(gateway, project=project_id)
    operation = (
        'mutation { administration { createRole(roleName:"pengolo_reader") } }'
    )
    try:
        await gateway.execute(token, operation)
    except GraphQLOperationError as denied:
        denied.require_forbidden(("administration", "createRole"))
    else:
        raise AssertionError("Ordinary project owners cannot create roles")
    await gateway.execute(administrator_token, operation)
    await _exercise_project_permissions(gateway, administrator_token)
    shared = await execute_pengolo_object_mutation(
        gateway,
        "savePengoloProject",
        {
            "name": "Shared operations",
            "icon": "📊",
            "color": "#d97706",
            "shared": True,
            "roles": ["pengolo_reader"],
            "contextMode": "project",
        },
    )
    shared_file = await upload_pengolo_file(
        gateway, project=_text(shared, "id")
    )
    await _denied(
        gateway,
        "pengoloDownload",
        {"id": _text(shared_file, "id")},
        actor=OUTSIDER_ID,
    )
    before = await gateway.execute(
        authenticated_token(OUTSIDER_ID), "query { pengoloProjects { id } }"
    )
    assert _text(shared, "id") not in str(before.get("pengoloProjects"))
    await gateway.execute(
        administrator_token,
        f'mutation {{ administration {{ assignRoleToUser(userId:"{OUTSIDER_ID}",roleName:"pengolo_reader") }} }}',
    )
    after = await gateway.execute(
        authenticated_token(OUTSIDER_ID), "query { pengoloProjects { id } }"
    )
    assert _text(shared, "id") in str(after.get("pengoloProjects"))
    causal = await read_causal_cohort(measured=measured)
    assert causal is not None
    shared_prompt = json.dumps(
        {
            "entity_id": state.entity_id,
            "causal_entity_id": causal,
            "question": "Review the private graph context",
            "calculator_only": True,
            "pengolo": True,
        }
    )
    accessible = await execute_pengolo_object_mutation(
        gateway,
        "sendPengolo",
        {
            "idempotencyKey": str(uuid.uuid4()),
            "projectId": _text(shared, "id"),
            "prompt": shared_prompt,
            "modelAlias": "fixture",
        },
        actor=OUTSIDER_ID,
    )
    accessible_id = _text(_pengolo_object(accessible.get("generation")), "id")
    await eventually(
        lambda: completed_pengolo_generation(
            gateway, accessible_id, actor=OUTSIDER_ID
        ),
        timeout_seconds=_SHARED_GENERATION_TIMEOUT_SECONDS,
        description="shared project without private graph context",
        abort_on=(GenerationFailure, GraphQLOperationError),
    )
    restricted = await execute_pengolo_object_mutation(
        gateway,
        "sendPengolo",
        {
            "idempotencyKey": str(uuid.uuid4()),
            "projectId": _text(shared, "id"),
            "prompt": shared_prompt,
            "modelAlias": "fixture",
            "graphContext": {"kind": "entity", "id": state.entity_id},
        },
        actor=OUTSIDER_ID,
    )

    restricted_id = _text(_pengolo_object(restricted.get("generation")), "id")

    async def graph_denied() -> bool | None:
        return require_graph_unavailable(
            await read_pengolo_events(gateway, restricted_id, actor=OUTSIDER_ID)
        )

    await eventually(
        graph_denied,
        timeout_seconds=_SHARED_GENERATION_TIMEOUT_SECONDS,
        description="independent private graph authorization",
        abort_on=(AssertionError,),
    )
    download = await execute_pengolo_object_mutation(
        gateway,
        "pengoloDownload",
        {"id": _text(shared_file, "id")},
        actor=OUTSIDER_ID,
    )
    async with httpx.AsyncClient(
        base_url="https://127.0.0.1:18080",
        verify=gateway_tls_context(),
        timeout=30,
    ) as client:
        downloaded = await client.get(
            _text(download, "url"),
            headers={
                "authorization": "Bearer " + authenticated_token(OUTSIDER_ID)
            },
        )
        assert (
            downloaded.status_code == 200
            and "no-store" in downloaded.headers.get("cache-control", "")
        )
        await gateway.execute(
            administrator_token,
            f'mutation {{ administration {{ unassignRoleFromUser(userId:"{OUTSIDER_ID}",roleName:"pengolo_reader") }} }}',
        )
        revoked = await client.get(
            _text(download, "url"),
            headers={
                "authorization": "Bearer " + authenticated_token(OUTSIDER_ID)
            },
        )
        assert revoked.status_code == 404
    await _denied(
        gateway,
        "pengoloDownload",
        {"id": _text(shared_file, "id")},
        actor=OUTSIDER_ID,
    )
    await _denied(
        gateway, "pengoloDownload", {"id": "../other-tenant/private.pdf"}
    )
    await _denied(
        gateway,
        "beginPengoloUpload",
        {
            "name": "../private.pdf",
            "mime": "application/pdf",
            "size": 100,
            "checksum": base64.b64encode(bytes(32)).decode(),
        },
    )
    await require_invalid_pengolo_input(
        gateway,
        "beginPengoloUpload",
        {
            "name": "private.txt",
            "mime": "text/plain",
            "size": 100,
            "checksum": base64.b64encode(bytes(32)).decode(),
            "key": "other/private.txt",
        },
        "key",
    )
    plan = {
        "entity_id": state.entity_id,
        "causal_entity_id": causal,
        "question": "Review the operational evidence",
        "pengolo": True,
    }
    base: dict[str, object] = {
        "idempotencyKey": str(uuid.uuid4()),
        "prompt": json.dumps(plan),
        "modelAlias": "fixture",
        "graphContext": {"kind": "entity", "id": state.entity_id},
    }
    await require_invalid_pengolo_input(
        gateway,
        "sendPengolo",
        {**base, "reasoningEffort": "high"},
        "reasoningEffort",
    )
    await _denied(
        gateway,
        "sendPengolo",
        {**base, "projectId": project_id, "fileIds": [_text(personal, "id")]},
    )

    async def searchable_library_file() -> bool:
        result = await gateway.execute(
            authenticated_token(UPLOADER_ID),
            "query($input:DocumentSearchInput!){documentSearch(input:$input){hits{sourceId}}}",
            {
                "input": {
                    "query": "evidence",
                    "mode": "lexical",
                    "fileIds": [_text(personal, "id"), _text(duplicate, "id")],
                }
            },
        )
        return bool(_pengolo_object(result.get("documentSearch")).get("hits"))

    await eventually(
        searchable_library_file,
        timeout_seconds=60,
        description="personal file is discoverable through document_search",
    )
    documents = await execute_pengolo_object_mutation(
        gateway,
        "sendPengolo",
        {
            **base,
            "idempotencyKey": str(uuid.uuid4()),
            "fileIds": [_text(personal, "id")],
            "prompt": json.dumps(
                {
                    "entity_id": state.entity_id,
                    "causal_entity_id": causal,
                    "question": "evidence",
                    "library": True,
                }
            ),
        },
    )
    document_page = await eventually(
        lambda: completed_pengolo_generation(
            gateway, _text(_pengolo_object(documents.get("generation")), "id")
        ),
        timeout_seconds=90,
        description="selected library file and direct attachment",
        abort_on=(GenerationFailure,),
    )
    document_answer = _generation_answer(
        require_sequence(document_page.get("events"), "document output")
    )
    metadata = require_sequence(
        _pengolo_object(document_answer.get("document_search")).get("hits"),
        "document search hits",
    )
    assert metadata, {
        key: _pengolo_object(document_answer.get("document_search")).get(key)
        for key in ("status", "warnings", "engine")
    }
    assert metadata and all(
        "attachment" not in require_mapping(file, "library file")
        for file in metadata
    )
    chosen = _text(_pengolo_object(document_answer.get("read_file")), "id")
    assert chosen == _text(
        require_mapping(metadata[0], "selected library file"), "sourceId"
    )
    assert chosen in {_text(personal, "id"), _text(duplicate, "id")}
    assert (
        json.dumps(document_answer.get("_documents")).count(
            "Confidential operational evidence"
        )
        >= 2
    )
    # The chatbot phase already exercises graph search and causal retrieval.
    replay_request = {
        **base,
        "prompt": json.dumps({**plan, "calculator_only": True}),
    }
    first = await execute_pengolo_object_mutation(
        gateway, "sendPengolo", replay_request
    )
    retry = await execute_pengolo_object_mutation(
        gateway, "sendPengolo", replay_request
    )
    assert _text(_pengolo_object(first.get("chat")), "id") == _text(
        _pengolo_object(retry.get("chat")), "id"
    )
    await _denied(
        gateway, "sendPengolo", {**replay_request, "prompt": "Changed payload"}
    )
    await _denied(gateway, "sendPengolo", replay_request, actor=OUTSIDER_ID)
    generation_id = _text(_pengolo_object(first.get("generation")), "id")
    # There is deliberately no subscription while the model continues running.
    page = await eventually(
        lambda: completed_pengolo_generation(gateway, generation_id),
        timeout_seconds=90,
        description="detached Pengolo generation",
        abort_on=(GenerationFailure,),
    )
    events = require_sequence(page.get("events"), "output")
    assert [
        require_mapping(event, "event").get("sequence") for event in events
    ] == list(range(1, len(events) + 1))
    assert any(
        require_mapping(event, "event").get("kind") == "tool"
        and require_mapping(event, "event").get("content") == "context"
        for event in events
    )
    answer = _generation_answer(events)
    metadata = require_mapping(answer.get("_fixture"), "provider settings")
    assert metadata.get("reasoning_effort") == "medium"
    assert metadata.get("graph_context_received") is True
    assert answer.get("run_python") == 2
    chat_id = _text(_pengolo_object(first.get("chat")), "id")
    chat = _pengolo_object(
        (
            await gateway.execute(
                token,
                "query Chat($id:String!) { pengoloChat(id:$id) { id revision data { activeGeneration } } }",
                {"id": chat_id},
            )
        ).get("pengoloChat")
    )
    await execute_pengolo_object_mutation(
        gateway,
        "updatePengoloChat",
        {
            "id": chat_id,
            "revision": chat.get("revision"),
            "projectId": project_id,
            "moveProject": True,
        },
    )
    assert (await read_pengolo_events(gateway, generation_id)).get(
        "status"
    ) == "completed"
    chat = _pengolo_object(
        (
            await gateway.execute(
                token,
                "query Chat($id:String!) { pengoloChat(id:$id) { id revision data { activeGeneration } } }",
                {"id": chat_id},
            )
        ).get("pengoloChat")
    )
    assert (
        await execute_pengolo_mutation(
            gateway,
            "deletePengoloChat",
            {
                "id": chat_id,
                "revision": chat.get("revision"),
            },
        )
        is True
    )
    assert _text(
        await execute_pengolo_object_mutation(
            gateway, "pengoloDownload", {"id": _text(personal, "id")}
        ),
        "url",
    )
    await _denied(
        gateway,
        "sendPengolo",
        {
            **base,
            "idempotencyKey": str(uuid.uuid4()),
            "temporary": True,
            "fileIds": [_text(duplicate, "id")],
        },
    )
    with_library = await execute_pengolo_object_mutation(
        gateway,
        "sendPengolo",
        {
            **replay_request,
            "idempotencyKey": str(uuid.uuid4()),
            "temporary": True,
            "withLibrary": True,
            "fileIds": [_text(duplicate, "id")],
        },
    )
    await eventually(
        lambda: completed_pengolo_generation(
            gateway,
            _text(_pengolo_object(with_library.get("generation")), "id"),
            temporary=True,
        ),
        timeout_seconds=90,
        description="temporary generation with personal library",
        abort_on=(GenerationFailure,),
    )
    transient = await execute_pengolo_object_mutation(
        gateway,
        "sendPengolo",
        {
            **replay_request,
            "idempotencyKey": str(uuid.uuid4()),
            "temporary": True,
        },
    )
    temporary_chat = _text(_pengolo_object(transient.get("chat")), "id")
    temporary_id = _text(_pengolo_object(transient.get("generation")), "id")
    await eventually(
        lambda: completed_pengolo_generation(
            gateway, temporary_id, temporary=True
        ),
        timeout_seconds=90,
        description="temporary Pengolo generation",
        abort_on=(GenerationFailure,),
    )
    async with await psycopg.AsyncConnection.connect(
        POSTGRES_DSN
    ) as connection:
        async with connection.cursor() as cursor:
            await cursor.execute(
                "SELECT count(*) FROM pengolo_records WHERE tenant_id=%s AND id IN (%s,%s)",
                (TENANT_ID, temporary_chat, temporary_id),
            )
            assert await cursor.fetchone() == (0,)
            await cursor.execute(
                "UPDATE pengolo_records SET expires_at=0 WHERE tenant_id=%s AND kind='file' AND id=%s",
                (TENANT_ID, _text(personal, "id")),
            )
    await _denied(gateway, "pengoloDownload", {"id": _text(personal, "id")})
    assert (
        await execute_pengolo_mutation(
            gateway, "deletePengoloFile", {"id": _text(project_file, "id")}
        )
        is True
    )
    await _denied(gateway, "pengoloDownload", {"id": _text(project_file, "id")})
    slow = await execute_pengolo_object_mutation(
        gateway,
        "sendPengolo",
        {
            **base,
            "idempotencyKey": str(uuid.uuid4()),
            "prompt": json.dumps(
                {
                    "entity_id": state.entity_id,
                    "causal_entity_id": causal,
                    "question": "Slow work",
                    "slow": True,
                }
            ),
        },
    )
    slow_id = _text(_pengolo_object(slow.get("generation")), "id")
    await execute_pengolo_mutation(gateway, "cancelPengolo", {"id": slow_id})
    assert (await read_pengolo_events(gateway, slow_id)).get(
        "status"
    ) == "cancelled"
    await exercise_pengolo_browser(
        json.dumps(
            {
                "entity_id": state.entity_id,
                "causal_entity_id": causal,
                "question": "Live browser evidence",
                "pengolo": True,
                "calculator_only": True,
                "slow": True,
            }
        ),
        administrator=administrator,
    )
    print(
        "Pengolo: detached replay, medium reasoning, graph preflight, immutable uploads, library isolation, expiration, temporary storage and cancellation passed.",
        flush=True,
    )
