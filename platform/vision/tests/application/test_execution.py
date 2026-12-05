"""Contract tests for infrastructure-independent command execution."""

import asyncio
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from uuid import uuid4

import pytest
from galadril_ontology import (
    GolBlockContract,
    GolDenied,
    GolError,
    GolRequest,
    GolUnavailable,
)
from galadril_pipeline.config import PipelineStep, StepType
from galadril_pipeline.events import PipelineCommand, ResourceClass
from galadril_pipeline.telemetry_contract import ErrorCode, VisionPhase
from galadril_vision.application.execution import (
    CommandProcessingError,
    ExecutionRoute,
    PipelineExecutor,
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


def _route(name: str, tenant: str, handler: RecordingHandler) -> ExecutionRoute:
    return ExecutionRoute(
        execution_id=name,
        tenant_id=tenant,
        pipeline_id="daily",
        revision_id="rev1",
        steps=(_step(),),
        handlers={"save": handler},
    )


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


def test_selects_backend_by_published_route() -> None:
    first = RecordingHandler("postgres")
    second = RecordingHandler("alternative")
    executor = PipelineExecutor(
        (
            _route("tenant-a/daily/rev1", "tenant-a", first),
            _route("tenant-b/daily/rev1", "tenant-b", second),
        ),
        ontology_runtime=Admitted(),
    )
    result = asyncio.run(
        executor.process(_command("tenant-b/daily/rev1", tenant_id="tenant-b"))
    )
    assert result == {"backend": "alternative", "model": None}
    assert not first.commands
    assert len(second.commands) == 1


@pytest.mark.parametrize(
    ("updates", "message"),
    [
        ({"tenant_id": "tenant-b"}, "does not match a loaded tenant"),
        (
            {"pipeline": "tenant-a/daily/stale"},
            "does not match a loaded tenant",
        ),
        ({"step": "unpublished"}, "Unknown configured step"),
        ({"step_type": StepType.RESOLVE}, "does not match 'sink'"),
    ],
)
def test_rejects_invalid_command_before_handler(
    updates: dict[str, object], message: str
) -> None:
    handler = RecordingHandler("unused")
    admission = Admitted()
    executor = PipelineExecutor(
        (_route("tenant-a/daily/rev1", "tenant-a", handler),),
        ontology_runtime=admission,
    )

    with pytest.raises(CommandProcessingError, match=message):
        asyncio.run(executor.process(_command(**updates)))
    assert not admission.requests
    assert not handler.commands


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
    executor = PipelineExecutor(
        (_route("tenant-a/daily/rev1", "tenant-a", handler),),
        ontology_runtime=admission,
    )
    command = PipelineCommand.model_validate(
        _command().model_dump() | {"payload": payload}
    )

    with pytest.raises(
        CommandProcessingError, match="GOL source object unavailable"
    ):
        asyncio.run(executor.process(command))
    assert not admission.requests
    assert not handler.commands


def test_unavailable_runtime_is_reported_at_admission() -> None:
    handler = RecordingHandler("unused")
    executor = PipelineExecutor(
        (_route("tenant-a/daily/rev1", "tenant-a", handler),)
    )

    with pytest.raises(CommandProcessingError) as raised:
        asyncio.run(executor.process(_command()))

    assert raised.value.failure.code is ErrorCode.UNAVAILABLE
    assert raised.value.failure.phase is VisionPhase.RUNTIME_OPEN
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
    executor = PipelineExecutor(
        (_route("tenant-a/daily/rev1", "tenant-a", handler),),
        ontology_runtime=Admission(),
    )

    with pytest.raises(CommandProcessingError) as raised:
        asyncio.run(executor.process(_command()))

    assert raised.value.failure.code is code
    assert raised.value.failure.phase is phase
    if occurrence_id is not None:
        assert raised.value.failure.occurrence_id == occurrence_id
    assert len(handler.commands) == int(phase is VisionPhase.HANDLER)


def test_snapshots_step_definitions_and_bindings() -> None:
    handler = RecordingHandler("trusted")
    step = _step()
    bindings = {"save": handler}
    route = ExecutionRoute(
        execution_id="tenant-a/daily/rev1",
        tenant_id="tenant-a",
        pipeline_id="daily",
        revision_id="rev1",
        steps=(step,),
        handlers=bindings,
    )
    executor = PipelineExecutor((route,), ontology_runtime=Admitted())
    bindings.clear()
    assert step.params.model_extra is not None
    step.params.model_extra["marker"] = "changed"
    result = asyncio.run(executor.process(_command()))
    assert result == {"backend": "trusted", "model": None}
    assert "marker" not in (handler.steps[0].params.model_extra or {})


def test_rejects_duplicate_routes() -> None:
    route = _route(
        "tenant-a/daily/rev1", "tenant-a", RecordingHandler("unused")
    )
    with pytest.raises(ValueError, match="unique"):
        PipelineExecutor((route, route))


@pytest.mark.parametrize(
    "binding", [{}, {"unknown": RecordingHandler("unused")}]
)
def test_requires_exact_handler_bindings(
    binding: dict[str, RecordingHandler],
) -> None:
    with pytest.raises(ValueError, match="bindings"):
        PipelineExecutor(
            (
                ExecutionRoute(
                    "route", "tenant-a", "daily", "rev1", (_step(),), binding
                ),
            )
        )


def test_rejects_duplicate_steps() -> None:
    handler = RecordingHandler("unused")
    with pytest.raises(ValueError, match="unique"):
        PipelineExecutor(
            (
                ExecutionRoute(
                    "route",
                    "tenant-a",
                    "daily",
                    "rev1",
                    (_step(), _step()),
                    {"save": handler},
                ),
            )
        )


def test_requires_at_least_one_route() -> None:
    with pytest.raises(ValueError, match="At least one"):
        PipelineExecutor(())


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
    executor = PipelineExecutor(
        (
            ExecutionRoute(
                "tenant-a/daily/rev1",
                "tenant-a",
                "daily",
                "rev1",
                (child,),
                {"__linked_1": handler},
            ),
        ),
        ontology_runtime=ontology,
    )
    asyncio.run(
        executor.process(
            _command(
                step="__linked_1", payload={"origin": {"pipeline_id": "forged"}}
            )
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
    executor = PipelineExecutor(
        (
            ExecutionRoute(
                "tenant-a/daily/rev1",
                "tenant-a",
                "daily",
                "rev1",
                (step,),
                {"save": handler},
            ),
        ),
        ontology_runtime=ontology,
    )
    asyncio.run(executor.process(_command(step_type=step.type)))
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
    executor = PipelineExecutor(
        (
            ExecutionRoute(
                "tenant-a/daily/rev1",
                "tenant-a",
                "daily",
                "rev1",
                (step,),
                {"save": handler},
            ),
        ),
        ontology_runtime=Ontologies(),
    )
    with pytest.raises(
        CommandProcessingError, match="required binding unavailable"
    ):
        asyncio.run(executor.process(_command()))
    assert not handler.commands
