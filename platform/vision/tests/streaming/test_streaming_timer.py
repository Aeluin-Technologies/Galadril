"""Unit tests for deterministic cron command generation."""

import asyncio
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock

import pytest
from galadril_pipeline.config import (
    PipelineConfig,
    PipelineStep,
    Source,
    StepParams,
    StepType,
    TriggerType,
)
from galadril_pipeline.events import ResourceClass
from galadril_pipeline.routing import PipelineRouteTable
from galadril_vision.streaming.timer import (
    CronCommandPublisher,
    ScheduledCommandFactory,
)
from galadril_vision.streaming.topics import TopicLayout


def test_scheduled_targets_have_stable_distinct_command_ids() -> None:
    """Ensures timer replay is idempotent while each target remains distinct."""
    config = PipelineConfig(
        name="vision",
        sources=[
            Source(
                id="raw",
                topic="raw",
                match_pattern=".*",
                schema_path="schema.avsc",
            )
        ],
        pipeline=[
            PipelineStep(
                step="causal",
                type=StepType.CAUSAL,
                input_from=["raw"],
                params=StepParams.model_validate(
                    {
                        "trigger": TriggerType.CRON,
                        "cron": "0 * * * *",
                        "targets": ["entity:one", "entity:two"],
                    }
                ),
            )
        ],
    )
    factory = ScheduledCommandFactory(
        config, PipelineRouteTable(config), tenant_id="tenant_a"
    )
    scheduled_for = datetime(2026, 8, 10, 12, tzinfo=UTC)

    first = factory.commands_for(factory.schedules[0], scheduled_for)
    replay = factory.commands_for(factory.schedules[0], scheduled_for)

    assert [command.event_id for command in first] == [
        command.event_id for command in replay
    ]
    assert first[0].event_id != first[1].event_id
    assert all(command.tenant_id == "tenant_a" for command in first)
    assert first[0].resource_class is ResourceClass.CAUSAL
    assert first[0].payload["target"] == "entity:one"


@pytest.mark.anyio
@pytest.mark.parametrize("authorized", [False, True])
async def test_due_timer_publishes_only_with_authority(
    authorized: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = PipelineConfig(
        name="vision",
        sources=[
            Source(
                id="raw",
                topic="raw",
                match_pattern=".*",
                schema_path="schema.avsc",
            )
        ],
        pipeline=[
            PipelineStep(
                step="causal",
                type=StepType.CAUSAL,
                input_from=["raw"],
                params=StepParams.model_validate(
                    {
                        "trigger": TriggerType.CRON,
                        "cron": "0 * * * *",
                        "targets": ["entity:one"],
                    }
                ),
            )
        ],
    )
    factory = ScheduledCommandFactory(
        config, PipelineRouteTable(config), tenant_id="tenant_a"
    )
    stop = asyncio.Event()
    scheduled_for = datetime(2026, 8, 10, 12, tzinfo=UTC)
    occurrences = iter((scheduled_for,))

    def next_occurrence(expression: str, after: datetime) -> datetime:
        assert expression == "0 * * * *"
        occurrence = next(occurrences, None)
        if occurrence is not None:
            return occurrence
        stop.set()
        return after

    @asynccontextmanager
    async def permit(
        *_args: object, **_kwargs: object
    ) -> AsyncGenerator[None, None]:
        yield

    monkeypatch.setattr(
        "galadril_vision.streaming.timer._next_run", next_occurrence
    )
    publish = AsyncMock()
    broker = MagicMock(publish=publish)
    gate = MagicMock(protect=permit) if authorized else None
    topics = TopicLayout()
    publisher = CronCommandPublisher(
        factory=factory, publisher=broker, topics=topics, publication_gate=gate
    )

    await publisher.run(stop)

    assert stop.is_set()
    expected_topics = [
        topics.commands_for(ResourceClass.CAUSAL),
        topics.lineage,
    ]
    assert [call.args[1] for call in publish.await_args_list] == (
        expected_topics if authorized else []
    )


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "--import-mode=importlib"]))
