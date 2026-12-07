"""Check the cold-start fixture's publication boundary without Docker."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping

import pipeline_publication as publication
import pytest
from clients import (
    PIPELINE_ID,
    TENANT_ID,
    GatewayClient,
    SpiceDBProbe,
    require_empty_streaming_command_topics,
)
from confluent_kafka import TopicPartition
from environment import ComposeEnvironment
from gateway_scenario import GatewayScenario
from pipeline_definition import pipeline_fixture
from pydantic import JsonValue
from vision_cpu_fixture import VisionCpuConfiguration

_REVISION = "a" * 64
_HEAD = "b" * 64


class _FixtureGateway(GatewayClient):
    def __init__(self, events: list[str], released: bool) -> None:
        self.events = events
        self.released = released

    async def execute(
        self,
        token: str,
        query: str,
        variables: Mapping[str, object] | None = None,
        *,
        trace_id: str | None = None,
    ) -> dict[str, object]:
        assert token == "fixture-uploader"
        assert "pipelineDefinitions" in query
        self.events.append("registry-unpublished")
        return {
            "pipelineDefinitions": [
                {
                    "pipelineId": PIPELINE_ID,
                    "publishedRevisionId": _REVISION if self.released else None,
                }
            ]
        }


class _FixtureEnvironment(ComposeEnvironment):
    def __init__(self, events: list[str]) -> None:
        self.events = events

    async def start_streaming_vision_ingress(
        self, ingress: dict[str, JsonValue]
    ) -> None:
        assert ingress["tenants"] == [TENANT_ID]
        self.events.append("start-ingress")

    async def streaming_vision_ingress_ready(self) -> bool:
        self.events.append("ingress-ready")
        return True

    async def start_streaming_vision_workers(
        self, settings: VisionCpuConfiguration
    ) -> None:
        assert all(
            isinstance(profile, dict) and profile["revision_id"] == _REVISION
            for profile in settings.native.profiles.values()
        )
        self.events.append("start-workers")

    async def assert_streaming_vision_stable(
        self, settings: VisionCpuConfiguration
    ) -> None:
        assert settings.native.causal_worker is not None
        self.events.append("stable")


class _OffsetProbe:
    def __init__(self, bounds: tuple[int, int] | None) -> None:
        self.bounds = bounds
        self.topics: list[str] = []

    def get_watermark_offsets(
        self, partition: TopicPartition, timeout: float
    ) -> tuple[int, int] | None:
        assert partition.partition == 0
        assert timeout == 3.0
        self.topics.append(partition.topic)
        return self.bounds


def test_every_lifecycle_step_has_an_exact_worker_lane() -> None:
    definition = pipeline_fixture(TENANT_ID, PIPELINE_ID)
    profiles = publication.streaming_step_profiles(definition)
    assert [(profile.step, profile.lane) for profile in profiles] == [
        ("infer", "gpu"),
        ("resolve", "cpu"),
        ("sink", "cpu"),
        ("causal", "causal"),
        ("empirical_infer", "gpu"),
        ("empirical_resolve", "cpu"),
        ("empirical_sink", "cpu"),
    ]
    assert [profile.profile for profile in profiles] == [
        profile.step for profile in profiles
    ]
    with pytest.raises(AssertionError, match="Unconfigured streaming"):
        publication.streaming_step_profiles(
            {"pipeline": [{"step": "unconfigured", "type": "another-lane"}]}
        )


def test_pristine_command_topics_are_verified_on_every_lane() -> None:
    probe = _OffsetProbe((0, 0))

    require_empty_streaming_command_topics(probe)

    assert probe.topics == [
        "pipeline.commands.cpu.v1",
        "pipeline.commands.gpu.v1",
        "pipeline.commands.causal.v1",
    ]


@pytest.mark.parametrize("bounds", [(0, 1), (2, 2), None])
def test_unpublished_topics_reject_missing_or_previous_commands(
    bounds: tuple[int, int] | None,
) -> None:
    with pytest.raises(AssertionError, match="before publication"):
        require_empty_streaming_command_topics(_OffsetProbe(bounds))


@pytest.mark.parametrize("released", [False, True])
def test_ingress_starts_before_publication_and_workers_pin_runtime_revision(
    monkeypatch: pytest.MonkeyPatch, released: bool
) -> None:
    events: list[str] = []

    async def prepare_ontology(scenario: GatewayScenario) -> None:
        assert scenario.uploader_token == "fixture-uploader"
        events.append("prepare-ontology")

    async def no_commands() -> None:
        events.append("command-topics-empty")

    async def publish(
        scenario: GatewayScenario,
        definition: dict[str, object],
        *,
        review: publication.AuthoringReview | None = None,
    ) -> publication.FixturePublication:
        assert definition == pipeline_fixture(TENANT_ID, PIPELINE_ID)
        assert review is None
        events.append("publish")
        return publication.FixturePublication(_HEAD, _REVISION)

    async def worker_readiness() -> bool:
        events.append("worker-groups-ready")
        return True

    monkeypatch.setattr(
        publication, "assert_no_streaming_commands", no_commands
    )
    monkeypatch.setattr(
        publication, "_publish_fixture_ontology", prepare_ontology
    )
    monkeypatch.setattr(publication, "_publish_fixture_graph", publish)
    monkeypatch.setattr(publication, "vision_runtime_ready", worker_readiness)

    async def run() -> None:
        scenario = GatewayScenario(
            _FixtureEnvironment(events),
            _FixtureGateway(events, released),
            SpiceDBProbe(),
            "fixture-uploader",
            "fixture-outsider",
        )
        if released:
            with pytest.raises(AssertionError, match="already has a published"):
                await publication.start_streaming_pipeline(scenario)
        else:
            assert await publication.start_streaming_pipeline(scenario) == _HEAD

    asyncio.run(run())

    assert events[:4] == [
        "prepare-ontology",
        "start-ingress",
        "ingress-ready",
        "registry-unpublished",
    ]
    assert events[4:] == (
        []
        if released
        else [
            "command-topics-empty",
            "publish",
            "start-workers",
            "worker-groups-ready",
            "stable",
        ]
    )


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__]))
