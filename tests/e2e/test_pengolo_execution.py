"""Exercises generation checkpoints through the real authenticated services."""

import hashlib
import json
import uuid
from collections.abc import Mapping

import psycopg
import pytest
from assertions import eventually, require_json_object, require_mapping
from authentication import initialize_authentication, login_user
from clients import (
    OUTSIDER_ID,
    POSTGRES_DSN,
    TENANT_ID,
    UPLOADER_ID,
    GatewayClient,
    GraphQLOperationError,
    RelationshipSpec,
    SpiceDBProbe,
    capture_tempo_failure,
    gateway_tls_context,
    seed_users,
    vision_database_ready,
)
from environment import pipeline_environment

pytestmark = pytest.mark.anyio


async def _long_report_recovery(gateway: GatewayClient, token: str) -> None:
    """Recover a long report after a provider interruption through live owner grants."""
    saved = await gateway.execute(
        token,
        "mutation($input:PengoloAgentInput!){savePengoloAgent(input:$input){id}}",
        {
            "input": {
                "name": "Recovery probe",
                "mission": "Review the synthetic evidence.",
            }
        },
    )
    agent = require_mapping(saved.get("savePengoloAgent"), "specialist").get(
        "id"
    )
    assert isinstance(agent, str)
    prompt = json.dumps(
        dict(
            entity_id=uuid.uuid4().hex,
            causal_entity_id="test",
            question="Measure",
            report_probe=True,
        )
    )
    report = "界" * 196608
    member = "agent_" + agent
    digest = hashlib.sha256((member + "\0" + report).encode()).hexdigest()

    async def send(parameters: Mapping[str, object]) -> tuple[str, str]:
        result = await gateway.execute(
            token,
            "mutation($input:PengoloSendInput!){sendPengolo(input:$input){generation{id} chat{id}}}",
            {
                "input": {
                    "idempotencyKey": str(uuid.uuid4()),
                    "modelAlias": "fixture",
                    "prompt": prompt,
                    **parameters,
                }
            },
        )
        sent = require_mapping(result.get("sendPengolo"), "send result")
        generation = require_mapping(sent.get("generation"), "generation").get(
            "id"
        )
        chat = require_mapping(sent.get("chat"), "chat").get("id")
        assert isinstance(generation, str) and isinstance(chat, str)
        return generation, chat

    async def terminal(generation: str) -> Mapping[str, object]:
        async def poll() -> Mapping[str, object] | None:
            result = await gateway.execute(
                token,
                "query($id:String!){pengoloEvents(generationId:$id,after:0){status message{text}}}",
                {"id": generation},
            )
            page = require_mapping(
                result.get("pengoloEvents"), "generation status"
            )
            return (
                page
                if page.get("status") in ("failed", "cancelled", "completed")
                else None
            )

        return await eventually(
            poll, timeout_seconds=60, description="report recovery"
        )

    original, chat = await send({"agentIds": [agent]})
    failure = await terminal(original)
    assert failure.get("status") == "failed"
    message = require_mapping(failure.get("message"), "failure")
    assert message.get("text") == f"[Rapport 1](#report-{digest})"
    print("E2E stage: interrupted before synthesis", flush=True)
    query = "query($id:String!,$report:String!){pengoloEvents(generationId:$id,after:0,reportId:$report){specialistReport{id agentId content}}}"
    variables = {"id": original, "report": digest}
    data = await gateway.execute(token, query, variables)
    page = require_mapping(data.get("pengoloEvents"), "archived report")
    disclosed = require_mapping(page.get("specialistReport"), "specialist")
    assert disclosed.get("id") == digest and disclosed.get("agentId") == member
    assert disclosed.get("content") == report
    outsider = await login_user(OUTSIDER_ID)
    with pytest.raises(GraphQLOperationError) as denied:
        await gateway.execute(outsider, query, variables)
    (error,) = denied.value.errors
    assert denied.value.status_code == 200 and error.get("path") == [
        "pengoloEvents"
    ]
    assert (
        require_mapping(error.get("extensions"), "denial").get("code")
        == "REQUEST_FAILED"
    )
    print(
        "E2E stage: exact 196608 character report returned to its owner and denied to another user",
        flush=True,
    )

    again, same_chat = await send(
        {"chatId": chat, "resumeSource": original, "prompt": "Continuer"}
    )

    assert again != original and same_chat == chat
    result = await terminal(again)
    assert (
        await gateway.execute(token, query, {"id": again, "report": digest})
        == data
    )
    assert result.get("status") == "completed"
    answer = require_mapping(result.get("message"), "synthesis").get("text")
    assert isinstance(answer, str)
    assert require_json_object(answer, "model receipt") == {
        "specialists": 1,
        "observed": True,
    }
    print(
        "E2E stage: long specialist report restored and synthesized without a second specialist call",
        flush=True,
    )

    async with await psycopg.AsyncConnection.connect(POSTGRES_DSN) as db:
        async with db.cursor() as cursor:
            await cursor.execute(
                """SELECT count(*) FILTER (WHERE data->>'generation'=%s AND data->>'key'=%s),
                          count(*) FILTER (WHERE data->>'generation'=%s AND data->>'key'=%s),
                          max(octet_length(data->'value'->>'content')) FILTER (WHERE data->>'key'=%s)
                     FROM pengolo_records
                    WHERE tenant_id=%s AND kind='agent_state' AND data->>'generation' IN (%s,%s)""",
                (
                    original,
                    "team_report:" + member,
                    again,
                    "team_report:" + member,
                    "public_report:" + digest,
                    TENANT_ID,
                    original,
                    again,
                ),
            )
            assert await cursor.fetchone() == (1, 0, len(report.encode()))
    print(
        "E2E stage: PostgreSQL retained one original team archive and 589824 content bytes",
        flush=True,
    )


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


async def test_pengolo_checkpoint_smoke() -> None:
    """Checks that small public GraphQL limits do not reject internal checkpoints."""
    gateway = GatewayClient()
    spicedb = SpiceDBProbe()
    try:
        async with pipeline_environment() as environment:
            await eventually(
                environment.authentication_ready,
                timeout_seconds=90,
                description="identity readiness",
            )
            await seed_users()
            initialize_authentication(
                environment.identity_request,
                "https://127.0.0.1:18080",
                POSTGRES_DSN,
                gateway_tls_context(),
            )
            token = await login_user(UPLOADER_ID)
            await spicedb.touch(
                RelationshipSpec(
                    "tenant", TENANT_ID, "member", "user", OUTSIDER_ID
                ),
                RelationshipSpec(
                    "tenant", TENANT_ID, "member", "user", UPLOADER_ID
                ),
                RelationshipSpec(
                    "tenant", TENANT_ID, "administrator", "user", UPLOADER_ID
                ),
            )

            async def model_ready() -> bool:
                value = await gateway.execute(
                    token, "query { pengoloModels { defaultModel } }"
                )
                return (
                    require_mapping(
                        value.get("pengoloModels"), "model catalog"
                    ).get("defaultModel")
                    == "fixture"
                )

            await eventually(
                model_ready,
                timeout_seconds=180,
                description="Scribe model catalog readiness",
            )
            data = await gateway.execute(
                token,
                "mutation($input: PengoloSendInput!) { sendPengolo(input: $input) { generation { id } } }",
                {
                    "input": {
                        "idempotencyKey": str(uuid.uuid4()),
                        "modelAlias": "fixture",
                        "prompt": json.dumps(
                            {
                                "entity_id": "fixture",
                                "causal_entity_id": "fixture",
                                "question": "Verify two",
                                "calculator_only": True,
                                "pengolo": True,
                            }
                        ),
                    }
                },
            )
            sent = require_mapping(data.get("sendPengolo"), "send result")
            identifier = require_mapping(
                sent.get("generation"), "generation"
            ).get("id")
            assert isinstance(identifier, str)

            async def completed(stage: str) -> Mapping[str, object] | None:
                data = await gateway.execute(
                    token,
                    "query($id:String!) { pengoloEvents(generationId:$id, after:0, temporary:false) { status message { text } } }",
                    {"id": identifier},
                )
                result = require_mapping(
                    data.get("pengoloEvents"), "generation events"
                )
                status = result.get("status")
                if status in {"failed", "cancelled"}:
                    raise AssertionError(
                        f"{stage} generation ended with {status}"
                    )
                return result if status == "completed" else None

            result = await eventually(
                lambda: completed("Native checkpoint"),
                timeout_seconds=30,
                description="native checkpoint generation",
                abort_on=(AssertionError,),
            )
            text = require_mapping(
                result.get("message"), "published message"
            ).get("text")
            assert isinstance(text, str)
            answer = require_json_object(text, "published calculation")
            assert answer.get("run_python") == 2
            await environment.prepare_vision_database()
            await eventually(
                vision_database_ready,
                timeout_seconds=180,
                description="Vision retrieval schema readiness",
            )
            trace_id = uuid.uuid4().hex
            data = await gateway.execute(
                token,
                "mutation($input: PengoloSendInput!) { sendPengolo(input: $input) { generation { id } } }",
                {
                    "input": {
                        "idempotencyKey": str(uuid.uuid4()),
                        "modelAlias": "fixture",
                        "prompt": json.dumps(
                            {
                                "entity_id": "mcp_probe_no_entity",
                                "causal_entity_id": "mcp_probe_no_entity",
                                "question": "Verify workspace MCP transport",
                                "pengolo": True,
                            }
                        ),
                    }
                },
                trace_id=trace_id,
            )
            identifier = require_mapping(
                require_mapping(data.get("sendPengolo"), "MCP send result").get(
                    "generation"
                ),
                "MCP generation",
            ).get("id")
            assert isinstance(identifier, str)
            async with capture_tempo_failure(trace_id):
                result = await eventually(
                    lambda: completed("Workspace MCP"),
                    timeout_seconds=60,
                    description="workspace MCP generation",
                    abort_on=(AssertionError,),
                )
            text = require_mapping(result.get("message"), "MCP response").get(
                "text"
            )
            assert isinstance(text, str)
            answer = require_json_object(text, "MCP tool results")
            search = require_mapping(
                answer.get("search"), "real MCP search result"
            )
            assert search.get("evidence") == [], (
                "An unavailable tool is not a successful empty search"
            )
            await _long_report_recovery(gateway, token)
    finally:
        await gateway.close()


if __name__ == "__main__":
    raise SystemExit(
        pytest.main([__file__, "--import-mode=importlib", "--capture=no"])
    )
