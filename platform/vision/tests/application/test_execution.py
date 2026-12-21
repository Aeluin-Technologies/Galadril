"""Contract tests for infrastructure-independent command execution."""

import asyncio
import json
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from uuid import uuid4

import pytest
from galadril_ontology import (
    GatewayGolClient,
    GolBlockContract,
    GolDenied,
    GolError,
    GolRequest,
    GolRuntimeManager,
    GolUnavailable,
    protected_gol_state_effect,
)
from galadril_pipeline.config import PipelineStep
from galadril_pipeline.events import PipelineCommand, ResourceClass
from galadril_pipeline.telemetry_contract import ErrorCode, VisionPhase
from galadril_vision.application.errors import CommandProcessingError
from galadril_vision.application.execution import (
    OntologyAdmission,
    execute_bound_step,
)
from galadril_vision.application.ontology import ontology_contract
from pydantic import JsonValue


@pytest.mark.parametrize(
    ("parameters", "message"),
    [
        ({"gol_required_symbols": "mail::Message"}, "gol_required_symbols"),
        ({"gol_allowed_kinds": [42]}, "gol_allowed_kinds"),
        ({"gol_allowed_kinds": ["unknown"]}, "unsupported resource kind"),
        ({"gol_transfer_symbol_key": 42}, "must be symbol selectors"),
    ],
)
def test_invalid_ontology_declarations_cannot_bind(
    parameters: dict[str, object], message: str
) -> None:
    step = PipelineStep.model_validate(
        {
            "step": "route",
            "type": "algorithm",
            "input_from": ["source"],
            "capability_id": "utils.algorithm.email_context",
            "capability_version": "1.0.0",
            "params": parameters,
        }
    )

    with pytest.raises(CommandProcessingError, match=message):
        ontology_contract(step)


class RecordingHandler:
    def __init__(self, value: str) -> None:
        self.value = value
        self.commands: list[PipelineCommand] = []
        self.steps: list[PipelineStep] = []

    async def execute(
        self, command: PipelineCommand, step: PipelineStep
    ) -> dict[str, JsonValue]:
        self.commands.append(command)
        self.steps.append(step)
        return {"backend": self.value, "model": step.model}


def _step() -> PipelineStep:
    return PipelineStep.model_validate(
        {"step": "save", "type": "sink", "input_from": ["source"]}
    )


def _command(
    route: str = "tenant-a/daily/rev1", /, **updates: object
) -> PipelineCommand:
    values = {
        "correlation_id": uuid4(),
        "tenant_id": "tenant-a",
        "pipeline": route,
        "step": "save",
        "step_type": "sink",
        "resource_class": ResourceClass.CPU,
        "admission": "opaque",
    } | updates
    payload = values.get("payload", {})
    assert isinstance(payload, dict)
    values["payload"] = {
        **payload,
        "record": {
            "storage_path": f"s3://lake/{values['tenant_id']}/source/object"
        },
    }
    return PipelineCommand.model_validate(values)


class Admitted:
    def __init__(self) -> None:
        self.requests: list[GolRequest] = []

    @asynccontextmanager
    async def bind(
        self,
        request: GolRequest,
        contract: GolBlockContract,
        *,
        admission: str | None,
    ) -> AsyncGenerator[None]:
        assert admission == "opaque"
        self.requests.append(request)
        yield


async def _execute(
    command: PipelineCommand,
    handler: RecordingHandler,
    ontology: OntologyAdmission,
    *,
    step: PipelineStep | None = None,
) -> dict[str, JsonValue]:
    return await execute_bound_step(
        command,
        step=_step() if step is None else step,
        invoke=handler.execute,
        ontology=ontology,
        pipeline_id="daily",
        revision_id="rev1",
    )


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"record": "non-object"},
        {"record": {}},
        {"record": {"storage_path": "s3://lake/tenant-b/source/object"}},
    ],
)
def test_rejects_a_missing_or_mismatched_source_before_admission(
    payload: dict[str, JsonValue],
) -> None:
    handler = RecordingHandler("unused")
    admission = Admitted()
    command = PipelineCommand.model_validate(
        _command().model_dump() | {"payload": payload}
    )

    with pytest.raises(
        CommandProcessingError, match="GOL source object unavailable"
    ):
        asyncio.run(_execute(command, handler, admission))
    assert not admission.requests
    assert not handler.commands


@pytest.mark.parametrize(
    "phase", [VisionPhase.RUNTIME_OPEN, VisionPhase.HANDLER]
)
@pytest.mark.parametrize(
    ("error_type", "diagnostic_code", "use_occurrence", "code"),
    [
        (GolError, None, False, ErrorCode.INTERNAL),
        (GolUnavailable, None, False, ErrorCode.UNAVAILABLE),
        (GolDenied, None, True, ErrorCode.ACCESS_DENIED),
        (GolDenied, "future_authorization_code", True, ErrorCode.ACCESS_DENIED),
        (GolDenied, "ifc_violation", True, ErrorCode.IFC_VIOLATION),
    ],
)
def test_gol_failure_preserves_phase_and_upstream_correlation(
    phase: VisionPhase,
    error_type: type[GolError],
    diagnostic_code: str | None,
    use_occurrence: bool,
    code: ErrorCode,
) -> None:
    occurrence_id = uuid4() if use_occurrence else None
    error = error_type(
        "GOL decision failed",
        diagnostic_code=diagnostic_code,
        occurrence_id=occurrence_id,
    )

    class Admission:
        @asynccontextmanager
        async def bind(
            self,
            request: GolRequest,
            contract: GolBlockContract,
            *,
            admission: str | None,
        ) -> AsyncGenerator[None]:
            if phase is VisionPhase.RUNTIME_OPEN:
                raise error
            yield

    class Handler(RecordingHandler):
        async def execute(
            self, command: PipelineCommand, step: PipelineStep
        ) -> dict[str, JsonValue]:
            await super().execute(command, step)
            raise error

    handler = Handler("unused")
    with pytest.raises(CommandProcessingError) as raised:
        asyncio.run(_execute(_command(), handler, Admission()))

    assert raised.value.failure.code is code
    assert raised.value.failure.phase is phase
    if occurrence_id is not None:
        assert raised.value.failure.occurrence_id == occurrence_id
    assert len(handler.commands) == int(phase is VisionPhase.HANDLER)


@pytest.mark.parametrize("reject", ["transfer", "write"])
def test_trial_resolution_requires_separate_live_effects(reject: str) -> None:
    """Different denied effects can produce the same durable handler code."""
    symbol = "e2e.lifecycle::IdentityPrototype"
    step = PipelineStep.model_validate(
        {
            "step": "empirical_resolve",
            "type": "resolve",
            "input_from": ["empirical_infer"],
            "params": {"gol_state_symbol_key": symbol},
        }
    )
    command = _command(step=step.step, step_type="resolve")
    occurrence = uuid4()
    performed: list[str] = []

    class Gateway(GatewayGolClient):
        async def _post(
            self, path: str, payload: bytes, *, phase: str
        ) -> bytes:
            if phase == "open":
                return json.dumps(
                    {
                        "tenantId": command.tenant_id,
                        "ontologyId": "e2e.lifecycle",
                        "ontologyVersion": "1.0.0",
                        "sourceRevision": "rev1",
                        "generationId": "generation",
                        "contextId": "fixture",
                        "symbols": [
                            {
                                "key": symbol,
                                "kind": "entity",
                                "name": "IdentityPrototype",
                                "version": "1.0.0",
                            }
                        ],
                    }
                ).encode()
            assert path == "/internal/gol/effect"
            if phase == "finish":
                return b'{"allowed":true}'
            assert phase == "begin"
            if f'"operation":"{reject}"'.encode() in payload:
                raise GolDenied(
                    "fixture",
                    diagnostic_code="access_denied",
                    occurrence_id=occurrence,
                )
            return b'{"allowed":true,"permit":"fixture","receipts":[null]}'

    class Handler(RecordingHandler):
        async def execute(
            self, command: PipelineCommand, step: PipelineStep
        ) -> dict[str, JsonValue]:
            async with protected_gol_state_effect(
                operation="transfer",
                tenant_id=command.tenant_id,
                destination="identity_compute",
                purpose="identity_resolution",
            ):
                performed.append("transfer")
            async with protected_gol_state_effect(
                operation="write",
                tenant_id=command.tenant_id,
                destination="identity_state",
                purpose="identity_resolution",
                instance_id="fixture",
                proposal={"entity_id": "fixture"},
            ):
                performed.append("write")
            return {}

    ontology = GolRuntimeManager(Gateway("https://gateway.invalid"))
    with pytest.raises(CommandProcessingError) as raised:
        asyncio.run(_execute(command, Handler("fixture"), ontology, step=step))
    assert performed == ([] if reject == "transfer" else ["transfer"])
    assert raised.value.failure.code is ErrorCode.ACCESS_DENIED
    assert raised.value.failure.phase is VisionPhase.HANDLER
    assert raised.value.failure.occurrence_id == occurrence


def test_compiled_child_requests_ontology_through_deployed_root() -> None:
    class Ontologies:
        requests: list[GolRequest] = []

        @asynccontextmanager
        async def bind(
            self,
            request: GolRequest,
            contract: GolBlockContract,
            *,
            admission: str | None,
        ) -> AsyncGenerator[None]:
            self.requests.append(request)
            yield

    ontology = Ontologies()
    handler = RecordingHandler("child")
    child = PipelineStep.model_validate(
        {
            "step": "__linked_1",
            "type": "sink",
            "input_from": ["source"],
            "origin": {
                "pipeline_id": "child",
                "revision_id": "a" * 32,
                "block_id": "original",
            },
        }
    )
    asyncio.run(
        _execute(
            _command(
                step="__linked_1", payload={"origin": {"pipeline_id": "forged"}}
            ),
            handler,
            ontology,
            step=child,
        )
    )
    assert ontology.requests[0].pipeline_id == "daily"
    assert ontology.requests[0].pipeline_revision_id == "rev1"
    assert ontology.requests[0].block_id == "__linked_1"


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "--import-mode=importlib"]))


@pytest.mark.parametrize("explicit", [False, True])
@pytest.mark.parametrize(
    "capability",
    [
        "utils.output.reply",
        "utils.algorithm.compose_reply",
        "utils.algorithm.email_context",
        "utils.algorithm.decide_reply",
    ],
)
def test_email_blocks_preserve_their_ontology_requirements(
    explicit: bool,
    capability: str,
) -> None:
    class Ontologies:
        calls = 0

        @asynccontextmanager
        async def bind(
            self,
            request: GolRequest,
            contract: GolBlockContract,
            *,
            admission: str | None,
        ) -> AsyncGenerator[None]:
            self.calls += 1
            yield

    ontology = Ontologies()
    step = PipelineStep.model_validate(
        {
            "step": "save",
            "type": "sink"
            if capability == "utils.output.reply"
            else "algorithm",
            "input_from": ["source"],
            "capability_id": capability,
            "capability_version": "1.0.0",
            "params": {"gol_required_symbols": ["communication.mail::Message"]}
            if explicit
            else {},
        }
    )
    handler = RecordingHandler("mail")
    asyncio.run(
        _execute(_command(step_type=step.type), handler, ontology, step=step)
    )
    assert ontology.calls == 1
    assert len(handler.commands) == 1


def test_explicit_mail_ontology_flag_keeps_required_binding() -> None:
    class Ontologies:
        @asynccontextmanager
        async def bind(
            self,
            request: GolRequest,
            contract: GolBlockContract,
            *,
            admission: str | None,
        ) -> AsyncGenerator[None]:
            raise CommandProcessingError("required binding unavailable")
            yield

    step = PipelineStep.model_validate(
        {
            "step": "save",
            "type": "sink",
            "input_from": ["source"],
            "capability_id": "utils.output.reply",
            "capability_version": "1.0.0",
            "ontology_required": True,
        }
    )
    handler = RecordingHandler("mail")
    with pytest.raises(
        CommandProcessingError, match="required binding unavailable"
    ):
        asyncio.run(_execute(_command(), handler, Ontologies(), step=step))
    assert not handler.commands
