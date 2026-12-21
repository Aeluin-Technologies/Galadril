"""Exercise fenced identity decisions through the published scientific worker."""

import asyncio
import json
from collections.abc import Iterator
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

import pytest
from galadril_inference.common.types import PredictionRequest
from galadril_ontology import (
    GatewayGolClient,
    GolDenied,
    GolEffect,
    GolUnavailable,
)
from galadril_pipeline.config import StepType
from galadril_pipeline.events import Failure, PipelineCommand, ResourceClass
from galadril_scientific_worker.profiles import WorkerProfile
from galadril_scientific_worker.worker import NO_MODEL, PublishedWorker
from galadril_vision.common.config import PostgresConnectorConfig, VisionConfig
from galadril_vision.connectors.postgres.client import PostgresClient
from psycopg import Connection
from psycopg.rows import TupleRow
from pydantic import JsonValue, TypeAdapter
from testcontainers.community.postgres import PostgresContainer

from tests.e2e.empirical_data import TrialRow, load_trial_rows
from tests.e2e.fixtures.e2e_inference_model import E2EDeterministicModel
from tests.e2e.pipeline_definition import pipeline_fixture

_OBJECT = TypeAdapter(dict[str, JsonValue])
_STATE = "e2e.lifecycle::IdentityPrototype"
_STEP = "empirical_resolve"
_SOURCE = f"raw/trial/{'a' * 32}/trial-24.csv"
_IMAGE = (
    "ghcr.io/aeluin-technologies/galadril-database@sha256:"
    "b695275e4ae7fa776b2253d5ab58e83e2f306c10983ae06ecff3d452253d73a9"
)


async def _provision(config: PostgresConnectorConfig) -> None:
    client = PostgresClient(config)
    try:
        await client.connect(initialize_database_infrastructure=True)
    finally:
        await client.close()


@pytest.fixture(scope="module")
def postgres() -> Iterator[PostgresConnectorConfig]:
    """Use the trial database image and its non-superuser application role."""
    with (
        PostgresContainer(
            _IMAGE,
            username="postgres",
            password="postgres",
            dbname="postgres",
            driver=None,
        )
        .with_env("GALADRIL_APP_PASSWORD", "vision_contract")
        .with_command(
            "postgres -c listen_addresses=* "
            "-c shared_preload_libraries=timescaledb,age,pg_cron,pg_stat_statements,pg_wait_sampling,pg_textsearch"
        )
    ) as database:
        config = PostgresConnectorConfig(
            database="postgres",
            host=f"{database.get_container_host_ip()}:{database.get_exposed_port(5432)}",
            user="galadril_app",
            password="vision_contract",
            min_connections=1,
            max_connections=2,
            vector_search_timeout_ms=120000,
        )
        asyncio.run(_provision(config))
        yield config


def _config(
    profile: WorkerProfile, postgres: PostgresConnectorConfig
) -> VisionConfig:
    return VisionConfig.model_validate(
        {
            **pipeline_fixture(profile.tenant_id, profile.execution_id),
            "runtime_tenant_id": profile.tenant_id,
            "runtime_pipeline_id": profile.pipeline_id,
            "runtime_revision_id": profile.revision_id,
            "identity_resolution": {
                "enabled": True,
                "pipeline_probability_weight": 0.0,
                "candidate_log_prior": 3.0,
                "noise_log_prior": -10.0,
            },
            "connectors": {
                "postgres": postgres,
                "kafka": {
                    "brokers": ["localhost:9092"],
                    "schema_registry": "http://localhost:8081",
                    "consumer_group": "test",
                },
                "s3": {
                    "endpoint": "http://localhost:9000",
                    "region": "us-east-1",
                    "access_key": "test",
                    "secret_key": "test",
                    "bucket": "raw",
                },
                "spicedb": {"endpoint": "localhost:50051", "token": "test"},
            },
        }
    )


class _Gateway(GatewayGolClient):
    """Replace the transport only, retaining the GOL client's receipt checks."""

    def __init__(self) -> None:
        super().__init__("https://gateway.invalid")
        self.fault = ""
        self.occurrence = uuid4()
        self.openings: list[str] = []
        self.staged: GolEffect | None = None

    async def _post(self, path: str, payload: bytes, *, phase: str) -> bytes:
        body = _OBJECT.validate_json(payload)
        assert body["blockId"] == _STEP
        tenant = body["tenantId"]
        assert body["sourceObjectId"] == f"raw:{tenant}/{_SOURCE}"
        if phase == "open":
            return json.dumps(
                {
                    "tenantId": tenant,
                    "ontologyId": "e2e.lifecycle",
                    "ontologyVersion": "1.0.0",
                    "sourceRevision": "a" * 32,
                    "generationId": "generation",
                    "contextId": "fixture",
                    "symbols": [
                        {
                            "key": f"e2e.lifecycle::{name}",
                            "kind": "entity",
                            "name": name,
                            "version": "1.0.0",
                        }
                        for name in ("IdentityPrototype", "E2EEntity")
                    ],
                }
            ).encode()
        assert path == "/internal/gol/effect"
        if phase == "finish":
            if self.fault == f"{self.openings[-1]}-finish":
                assert body["succeeded"] is True
                self._refuse()
            return b'{"allowed":true}'
        assert phase == "begin"
        effects = body["effects"]
        assert isinstance(effects, list)
        (item,) = effects
        effect = GolEffect.model_validate(item)
        assert effect.target == _STATE
        assert effect.purpose == "identity_resolution"
        operation = effect.operation
        if operation == "read":
            assert body["selectReadable"] is True and effect.receipt
        assert effect.destination == (
            "identity_compute" if operation == "transfer" else "identity_state"
        )
        stage: str = operation
        if operation == "write":
            if self.staged is None:
                self.staged = effect
            else:
                assert self.staged == effect
                stage = "commit"
                self.staged = None
        self.openings.append(stage)
        if self.fault == stage:
            self._refuse()
        if operation == "read" and self.fault == "unavailable":
            raise GolUnavailable("unavailable", occurrence_id=self.occurrence)
        if operation == "read" and self.fault == "deadline":
            raise TimeoutError
        receipt = (
            "fixture"
            if operation == "write" and self.fault != "receipt"
            else None
        )
        return json.dumps(
            {
                "allowed": True,
                "permit": "fixture",
                "receipts": [receipt],
                "allowedReads": [True],
            }
        ).encode()

    def _refuse(self) -> None:
        raise GolDenied(
            "refused",
            diagnostic_code="access_denied",
            occurrence_id=self.occurrence,
        )


def _claim(
    database: Connection[TupleRow],
    profile: WorkerProfile,
    model: E2EDeterministicModel,
    row: TrialRow,
) -> dict[str, JsonValue]:
    """Bind the exact command and payload to a fresh controller claim."""
    token = uuid4()
    tenant = profile.tenant_id
    pipeline = profile.execution_id
    evidence = {
        "record_id": row.record_id,
        "condition": row.condition,
        "units_selected": row.units_selected,
    }
    prediction = model.predict(
        PredictionRequest(
            model_name="e2e_deterministic",
            features={"data": json.dumps(evidence, separators=(",", ":"))},
        )
    )
    command = PipelineCommand(
        correlation_id=uuid4(),
        tenant_id=tenant,
        pipeline=pipeline,
        step=_STEP,
        step_type=StepType.RESOLVE,
        resource_class=ResourceClass.CPU,
        admission="accepted",
        payload={
            "record": {
                "record_id": str(row.record_id),
                "source": "e2e_empirical",
                "timestamp": "2026-01-01T00:00:00Z",
                "storage_path": f"s3://raw/{tenant}/{_SOURCE}",
            },
            "data": {
                "prediction": _OBJECT.validate_python(prediction.prediction),
                "confidence": prediction.confidence,
                "model_name": prediction.model_name,
                "model_version": prediction.model_version,
                "raw_modality": "text",
            },
        },
    )
    database.execute(
        """
        INSERT INTO pipeline_executions (
            idempotency_key, tenant_id, pipeline, command_id, correlation_id,
            step, status, attempt, publication_revision, lease_expires_at,
            lease_token, sink_admission_sha256, sink_payload_sha256
        ) VALUES (%s, %s, %s, %s, %s, %s, 'running', 0, %s,
                  clock_timestamp() + INTERVAL '1 minute', %s, %s, %s)
        """,
        (
            f"vision/1/{pipeline}/{command.event_id}/{_STEP}",
            tenant,
            pipeline,
            str(command.event_id),
            str(command.correlation_id),
            _STEP,
            profile.revision_id,
            token,
            sha256(b"accepted").digest(),
            sha256(
                json.dumps(
                    command.payload, sort_keys=True, separators=(",", ":")
                ).encode()
            ).digest(),
        ),
    )
    return {
        "command": _OBJECT.validate_json(command.model_dump_json()),
        "execution_fence": {"lease_token": str(token)},
    }


@pytest.mark.parametrize(
    ("fault", "openings", "code", "phase"),
    [
        ("read", ["read"], "access_denied", "handler"),
        ("read-finish", ["read"], "access_denied", "handler"),
        ("unavailable", ["read"], "unavailable", "handler"),
        ("deadline", ["read"], "deadline_exceeded", "execute"),
        ("transfer", ["read", "transfer"], "access_denied", "handler"),
        ("transfer-finish", ["read", "transfer"], "access_denied", "handler"),
        ("write", ["read", "transfer", "write"], "access_denied", "handler"),
        (
            "write-finish",
            ["read", "transfer", "write"],
            "access_denied",
            "handler",
        ),
        ("receipt", ["read", "transfer", "write"], "access_denied", "handler"),
        (
            "commit",
            ["read", "transfer", "write", "commit"],
            "access_denied",
            "handler",
        ),
        (
            "commit-finish",
            ["read", "transfer", "write", "commit"],
            "access_denied",
            "handler",
        ),
        ("lock", [], "concurrent_conflict", "handler"),
    ],
)
def test_fenced_resolution_failure(
    postgres: PostgresConnectorConfig,
    tmp_path: Path,
    fault: str,
    openings: list[str],
    code: str,
    phase: str,
) -> None:
    """Separate rolled-back effects from a lost acknowledgement after commit."""
    profile = WorkerProfile(
        tenant_id=f"trial-{fault}",
        pipeline_id="trial",
        revision_id="a" * 32,
        step_id=_STEP,
    )
    model = E2EDeterministicModel()
    model.download(str(tmp_path))
    model.load(str(tmp_path))
    rows = (row for row in load_trial_rows() if row.condition == 1)
    initial, subsequent = next(rows), next(rows)
    gateway = _Gateway()
    worker = PublishedWorker(profile, _config(profile, postgres), gateway)
    worker.load(NO_MODEL)
    try:
        with Connection.connect(postgres.dsn, autocommit=True) as database:
            database.execute(
                "SELECT set_config('app.tenant_id', %s, false)",
                (profile.tenant_id,),
            )
            first = worker.execute(
                _STEP, _claim(database, profile, model, initial)
            )
            assert first["type"] == "completed", first.get("failure")
            assert gateway.openings == ["transfer", "write", "commit"]
            gateway.openings.clear()

            request = _claim(database, profile, model, subsequent)
            gateway.fault = fault
            with database.transaction():
                if fault == "lock":
                    database.execute(
                        "SELECT pg_advisory_xact_lock(1329879369, hashtext(%s))",
                        (profile.tenant_id,),
                    )
                result = worker.execute(_STEP, request)
            assert result["type"] == "failed"
            assert gateway.openings == openings
            counts = database.execute(
                """
                SELECT (SELECT count(*) FROM identity_prototypes),
                       (SELECT count(*) FROM identity_execution_outcomes),
                       (SELECT count(*) FROM pipeline_executions WHERE sink_effect_committed)
                """
            ).fetchone()
            committed = 2 if fault == "commit-finish" else 1
            assert counts == (committed, committed, committed)
            failure = Failure.model_validate(result["failure"])
            assert (failure.code.value, failure.phase.value) == (code, phase)
            remote = fault not in {"lock", "receipt", "deadline"}
            assert (failure.occurrence_id == gateway.occurrence) is remote
    finally:
        worker.drain()


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "--import-mode=importlib"]))
