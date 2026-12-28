"""One reviewed routing observation through Intake, Vision, the plugin and ESKG."""

import asyncio
from uuid import uuid4

import httpx
import psycopg
import pytest
from assertions import eventually, require_mapping
from clients import (
    PIPELINE_ID,
    POSTGRES_DSN,
    TENANT_ID,
    UPLOADER_ID,
    canonical_spicedb_object_id,
    consume_cpu_result,
    gateway_tls_context,
    vision_runtime_ready,
)
from galadril_pipeline.events import StepResult
from galadril_plugin_runtime.instances import InstanceRejected
from galadril_plugin_sdk.instances import InstanceBody, InstanceCommit
from galadril_plugin_sdk.knowledge import (
    KnowledgeQuery,
    Observation,
    Observations,
)
from galadril_vision.knowledge import Capture, certify_capture
from gateway_scenario import GatewayScenario, gateway_scenario
from gol_authoring import publish_gol_source
from paths.paths_host import (
    CAPABILITY,
    VERSION,
    approved_catalog,
    business_context,
    ontology_source,
    propose,
)
from pipeline_ingestion import upload_fixture_text
from pipeline_publication import publish_fixture_pipeline
from plugin_application import PluginApplication, grant_project, grant_source
from vision_cpu_fixture import (
    VISION_CPU_GROUPS,
    VisionCpuMode,
    cpu_pipeline_fixture,
    vision_cpu_configuration,
)

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend() -> str:
    """The service probes use asyncio."""
    return "asyncio"


async def _inference(session: GatewayScenario) -> tuple[str, StepResult]:
    publication = await publish_fixture_pipeline(
        session, dict(cpu_pipeline_fixture(TENANT_ID, PIPELINE_ID))
    )
    settings = vision_cpu_configuration(
        VisionCpuMode.LOCAL, TENANT_ID, PIPELINE_ID, publication.revision
    )
    await session.environment.start_cpu_vision(settings)
    await eventually(
        lambda: vision_runtime_ready(VISION_CPU_GROUPS),
        timeout_seconds=300,
        description="Vision ingress and native CPU inference",
    )
    key = await upload_fixture_text(
        session, b'{"customer_id":1042,"source_row":1}', "e2e-record.txt"
    )
    route = f"{TENANT_ID}/{PIPELINE_ID}/{publication.revision}"
    _, notification = await consume_cpu_result(0, route, key)
    return key, notification


async def _authorized(
    session: GatewayScenario, key: str, event: StepResult, actor: str
) -> StepResult:
    """Operator probe for this disposable stack. The event alone cannot grant access."""
    for kind, resource in (
        ("pipeline", f"{TENANT_ID}/{PIPELINE_ID}"),
        ("raw", canonical_spicedb_object_id(key)),
    ):
        if not await session.spicedb.allowed(
            resource_type=kind,
            resource_id=resource,
            permission="view",
            user_id=actor,
        ):
            raise InstanceRejected()
    async with await psycopg.AsyncConnection.connect(POSTGRES_DSN) as db:
        await db.execute("SET TRANSACTION READ ONLY")
        cursor = await db.execute(
            """SELECT result::text FROM pipeline_executions
               WHERE tenant_id=%s AND pipeline=%s AND command_id=%s AND step='infer'
               AND status='completed' AND result->>'event_id'=%s""",
            (TENANT_ID, event.pipeline, event.command_id, str(event.event_id)),
        )
        (stored,) = await cursor.fetchall()
        assert isinstance(stored[0], str)
        result = StepResult.model_validate_json(stored[0])
    assert result == event
    record = require_mapping(result.output.get("record"), "record")
    assert record.get("storage_path") == f"s3://lake/{key}"
    return result


def _routing_observation(event: StepResult) -> Observations:
    """Fixture graph records the observed route from source A to classifier bucket C."""
    data = require_mapping(event.output.get("data"), "model output")
    assert data.get("model_name") == "e2e_deterministic"
    prediction = require_mapping(data.get("prediction"), "prediction")
    assert prediction.get("scalar_evidence") == {"source_row": 1}
    bucket = {"retail-customer": "C"}.get(str(prediction.get("label")))
    assert bucket is not None
    return Observations(
        rows=(
            Observation(
                predicate="Edge", arguments=("A", bucket), refuted=False
            ),
        )
    )


async def test_reviewed_inference_is_idempotent_and_source_bound() -> None:
    """Do not promote a prediction without a fresh, explicit host decision."""
    async with (
        gateway_scenario(approved_catalog=approved_catalog()) as session,
        httpx.AsyncClient(
            verify=gateway_tls_context(), timeout=60, trust_env=False
        ) as http,
    ):
        app = PluginApplication(CAPABILITY, VERSION, business_context())
        installation, release = await app.activate(session, "ACTIVE")
        key, event = await _inference(session)

        async def resolve() -> StepResult:
            return await _authorized(session, key, event, UPLOADER_ID)

        with pytest.raises(InstanceRejected):
            await _authorized(session, key, event, "absent-principal")
        source = _routing_observation(await resolve())
        await publish_gol_source(
            session.gateway,
            session.uploader_token,
            app.context.ontology_id,
            ontology_source(),
        )
        await grant_project(session, installation)
        await grant_source(session, installation)
        workspace = str(uuid4())
        store = app.client(
            http, session.uploader_token, installation, workspace
        )
        definition = (await store.describe("Graph")).definition
        instance = await app.reserve(session, installation, workspace, "Graph")
        approved = InstanceCommit(
            instance_id=instance,
            request_id=str(event.event_id),
            definition=definition,
            expected_revision=0,
            body=InstanceBody(fields={"observations": source.field_value()}),
        )
        capture = Capture.review(event, approved)
        proposal = await asyncio.to_thread(propose, source, release)
        query = KnowledgeQuery(
            program="Paths", predicate="Reach", arguments=("A", "C")
        )

        async def submit() -> str:
            result = await certify_capture(
                store,
                capture,
                resolve,
                proposal,
                output_key="graph",
                approved=approved,
                query=query,
            )
            return result.status

        assert await submit() == "supported"
        assert await submit() == "supported"
        saved = await store.get(instance)
        assert saved.revision == 1 and saved.body == approved.body
        async with await psycopg.AsyncConnection.connect(POSTGRES_DSN) as db:
            cursor = await db.execute(
                """SELECT count(*) FROM gol_instance_revisions
                   WHERE tenant_id=%s AND instance_id=%s AND request_id=%s AND writer_id=%s""",
                (TENANT_ID, instance, str(event.event_id), UPLOADER_ID),
            )
            assert await cursor.fetchone() == (1,)
            cursor = await db.execute(
                "SELECT count(*) FROM eskg.activation WHERE tenant=%s",
                (TENANT_ID,),
            )
            assert await cursor.fetchone() == (1,)


if __name__ == "__main__":
    raise SystemExit(
        pytest.main([__file__, "--import-mode=importlib", "--capture=no"])
    )
