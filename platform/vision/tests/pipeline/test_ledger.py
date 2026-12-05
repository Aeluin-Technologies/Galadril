"""Unit tests for idempotent pipeline execution claims."""

from contextlib import AbstractAsyncContextManager, nullcontext
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest
from galadril_pipeline.config import StepType
from galadril_pipeline.events import (
    EventStatus,
    PipelineCommand,
    ResourceClass,
    StepResult,
)
from galadril_vision.pipeline.ledger import (
    ClaimState,
    MemoryExecutionLedger,
    PostgresExecutionLedger,
)


def _command() -> PipelineCommand:
    """Builds a stable command fixture used across duplicate claims."""
    return PipelineCommand(
        correlation_id=uuid4(),
        tenant_id="tenant-alpha",
        pipeline="vision",
        step="infer",
        step_type=StepType.INFERENCE,
        resource_class=ResourceClass.GPU,
    )


def _result(command: PipelineCommand) -> StepResult:
    """Builds the durable result stored for a completed command."""
    return StepResult(
        correlation_id=command.correlation_id,
        causation_id=command.event_id,
        pipeline=command.pipeline,
        command_id=command.event_id,
        step=command.step,
        step_type=command.step_type,
        resource_class=command.resource_class,
        status=EventStatus.COMPLETED,
        duration_seconds=0.1,
    )


def _postgres_mocks() -> tuple[MagicMock, AsyncMock]:
    """Creates a client and exposes the tenant connection's observable SQL calls."""
    execute = AsyncMock()
    connection = MagicMock(
        execute=execute, transaction=MagicMock(side_effect=nullcontext)
    )

    def connection_for(
        tenant_id: str,
    ) -> AbstractAsyncContextManager[MagicMock]:
        assert tenant_id == "tenant-alpha"
        return nullcontext(connection)

    client = MagicMock(tenant_connection=connection_for)
    return client, execute


@pytest.mark.anyio
async def test_completed_claim_replays_durable_result() -> None:
    """Ensures redelivery resumes publication without rerunning the actor."""
    ledger = MemoryExecutionLedger()
    command = _command()
    claim = await ledger.claim(command)
    assert claim.state is ClaimState.ACQUIRED

    result = _result(command)
    await ledger.complete(command, result)

    duplicate = await ledger.claim(command)
    assert duplicate.state is ClaimState.COMPLETED
    assert duplicate.result == result


@pytest.mark.anyio
async def test_live_duplicate_is_not_acquired() -> None:
    """Prevents concurrent delivery from dispatching the same logical task twice."""
    ledger = MemoryExecutionLedger()
    command = _command()

    assert (await ledger.claim(command)).state is ClaimState.ACQUIRED
    assert (await ledger.claim(command)).state is ClaimState.IN_PROGRESS


@pytest.mark.anyio
async def test_postgres_claim_acquires_new_command_atomically() -> None:
    """Ensures an inserted idempotency row grants the execution lease."""
    client, execute = _postgres_mocks()
    inserted = MagicMock()
    inserted.fetchone = AsyncMock(return_value=("key",))
    execute.return_value = inserted

    claim = await PostgresExecutionLedger(client).claim(_command())

    assert claim.state is ClaimState.ACQUIRED
    assert execute.await_count == 1


@pytest.mark.anyio
async def test_postgres_claim_replays_completed_result() -> None:
    """Ensures duplicate delivery reads the durable result without actor work."""
    client, execute = _postgres_mocks()
    command = _command()
    expected = _result(command)
    inserted = MagicMock()
    inserted.fetchone = AsyncMock(return_value=None)
    acquired = MagicMock()
    acquired.fetchone = AsyncMock(return_value=None)
    existing = MagicMock()
    existing.fetchone = AsyncMock(
        return_value=("completed", expected.model_dump(mode="json"))
    )
    execute.side_effect = (inserted, acquired, existing)

    claim = await PostgresExecutionLedger(client).claim(command)

    assert claim.state is ClaimState.COMPLETED
    assert claim.result == expected


@pytest.mark.anyio
async def test_postgres_defers_before_dispatch_without_recording_failure() -> (
    None
):
    """Releases the lease while retaining the last safe publication diagnostic."""
    client, execute = _postgres_mocks()
    command = _command()

    def record(sql: str, parameters: tuple[object, ...]) -> None:
        assert "SET error = %s, lease_expires_at = NOW()" in sql
        assert "status = 'running' AND attempt = %s" in sql
        assert parameters == (
            "Pipeline execution unavailable (running_lineage)",
            command.idempotency_key,
            command.attempt,
        )

    execute.side_effect = record
    await PostgresExecutionLedger(client).defer(
        command,
        RuntimeError("Pipeline execution unavailable (running_lineage)"),
    )
    execute.assert_awaited_once()


@pytest.mark.anyio
async def test_postgres_complete_detects_lost_lease() -> None:
    """Prevents a stale worker from overwriting a lease owned elsewhere."""
    client, execute = _postgres_mocks()
    command = _command()
    updated = MagicMock(rowcount=0)
    execute.return_value = updated

    with pytest.raises(RuntimeError, match="Execution lease was lost"):
        await PostgresExecutionLedger(client).complete(
            command, _result(command)
        )


@pytest.fixture
def anyio_backend() -> str:
    """Runs async contracts on the production asyncio backend."""
    return "asyncio"


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "--import-mode=importlib"]))
