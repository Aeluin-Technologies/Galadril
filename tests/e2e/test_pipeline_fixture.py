"""Checks the real E2E DAG without importing model or Docker runtimes."""

import asyncio
import hashlib
import re

import pytest
from galadril_pipeline.config import PipelineConfig
from galadril_pipeline.routing import PipelineRouteTable
from pipeline_definition import attachment_source, pipeline_fixture
from pipeline_measurements import capture


def test_empirical_pipeline_routes_are_streaming_safe() -> None:
    """Both sources compile without an implicit streaming join."""
    routes = PipelineRouteTable(
        PipelineConfig.model_validate(pipeline_fixture("tenant", "pipeline"))
    )
    assert routes.entry_steps("e2e_text") == ("infer",)
    assert routes.entry_steps("e2e_empirical") == ("empirical_infer",)
    assert routes.route("empirical_resolve").dependencies == (
        "empirical_infer",
    )


@pytest.mark.parametrize("size", [24, 205])
def test_each_trial_cohort_matches_the_published_intake_source(
    size: int,
) -> None:
    config = PipelineConfig.model_validate(
        pipeline_fixture("tenant", "pipeline")
    )
    source = next(
        source for source in config.sources if source.id == "e2e_empirical"
    )
    assert re.fullmatch(
        source.match_pattern, f"tenant/raw/trial/{'a' * 32}/trial-{size}.csv"
    )


def test_failing_upload_matches_the_tenant_scoped_inference_source() -> None:
    config = PipelineConfig.model_validate(
        pipeline_fixture("tenant", "pipeline")
    )
    source = next(
        source for source in config.sources if source.id == "e2e_text"
    )
    key = f"raw/default/{'a' * 32}/e2e-failing-record.txt"

    assert re.fullmatch(source.match_pattern, f"tenant/{key}")
    assert not re.fullmatch(source.match_pattern, f"outsider/{key}")


def test_every_pipeline_publication_names_its_bound_gol_contract() -> None:
    """Kafka dispatch cannot infer a transfer contract from a model name."""
    config = PipelineConfig.model_validate(
        pipeline_fixture("tenant", "pipeline")
    )
    for step in config.pipeline:
        assert step.params.model_dump().get("gol_transfer_symbol_key") in {
            "e2e.lifecycle::E2EEntity",
            "e2e.lifecycle::E2EObservation",
        }


def test_resolvers_name_their_gol_state_contract() -> None:
    """The resolver cannot infer a state contract from a Kafka transfer key."""
    config = PipelineConfig.model_validate(
        pipeline_fixture("tenant", "pipeline")
    )
    resolvers = [step for step in config.pipeline if step.type == "resolve"]
    assert len(resolvers) == 2
    for step in resolvers:
        assert (
            step.params.model_dump().get("gol_state_symbol_key")
            == "e2e.lifecycle::IdentityPrototype"
        )


def test_on_demand_causal_step_has_no_streaming_input() -> None:
    """The lifecycle dispatches causal work explicitly after collecting data."""
    config = PipelineConfig.model_validate(
        pipeline_fixture("tenant", "pipeline")
    )
    causal = next(step for step in config.pipeline if step.step == "causal")
    parameters = causal.params.model_dump()
    assert parameters.get("trigger") == "on_demand"
    assert parameters.get("k_max") == 0
    assert parameters.get("gol_state_symbol_key") == "e2e.lifecycle::CausalRun"
    assert (
        parameters.get("gol_derived_symbol_key") == "e2e.lifecycle::CausalLink"
    )
    assert parameters.get("gol_required_symbols") == [
        "e2e.lifecycle::ObservationState"
    ]
    assert not causal.input_from


def test_investigation_requires_a_bound_consumer_before_publication() -> None:
    """A CausalRun needs a required ontology even on its first draft."""
    plan: dict[str, object] = {"version": 1, "modifier": "z", "outcome": "y"}
    config = PipelineConfig.model_validate(
        pipeline_fixture("tenant", "pipeline", investigation=plan)
    )
    causal = next(step for step in config.pipeline if step.step == "causal")
    assert causal.ontology_required is True
    assert causal.params.model_dump()["investigation"] == plan
    source = next(item for item in config.sources if item.id == "e2e_text")
    assert re.fullmatch(
        source.match_pattern, "tenant/raw/default/e2e-record-165.txt"
    )
    assert not re.fullmatch(
        source.match_pattern, "other/raw/default/e2e-record-165.txt"
    )


def test_measurements_keep_the_observed_clock() -> None:
    """Keep actual millisecond offsets and original payload across capture."""
    readings = iter([1_110, 2_501, 3_509, 4_493])
    delays: list[float] = []

    async def sleep(duration: float) -> None:
        delays.append(duration)

    batch = asyncio.run(
        capture(
            3,
            lambda index: str(index).encode(),
            now_ms=lambda: next(readings),
            monotonic=lambda: 0.0,
            wait=sleep,
        )
    )
    assert delays == pytest.approx([1.39, 2.39, 3.39])
    assert [sample.utc_ms for sample in batch] == [2501, 3509, 4493]
    for index, sample in enumerate(batch):
        expected = (
            f'{{"timestamp":{sample.utc_ms},"content":"{index}","encoding":"utf-8"}}'
        ).encode()
        assert sample.content == expected
        assert sample.digest == hashlib.sha256(expected).hexdigest()


@pytest.mark.parametrize("second", [1501, 2570, 4000])
def test_capture_rejects_invalid_sequence(second: int) -> None:
    """Never fill a missing bucket or move a sample to the next tick."""
    readings = iter([1110, 2501, second])
    observed: list[int] = []

    async def sleep(duration: float) -> None:
        assert duration >= 0.0

    def observe(index: int) -> bytes:
        observed.append(index)
        return b"observation"

    with pytest.raises(ValueError, match="nonconsecutive"):
        asyncio.run(
            capture(3, observe, now_ms=lambda: next(readings), wait=sleep)
        )
    assert observed == [0, 1]


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "--import-mode=importlib"]))


def test_attachment_only_source_never_triggers_a_command() -> None:
    graph = pipeline_fixture("tenant", "pipeline")
    original = PipelineConfig.model_validate(graph)
    graph["sources"] = [attachment_source("tenant", "E2EEntity")]
    graph["pipeline"] = [
        step for step in original.pipeline if step.step == "infer"
    ]
    config = PipelineConfig.model_validate(graph)
    (source,) = config.sources
    secondary = source.secondary_ingestion
    assert secondary is not None
    assert secondary.contract.effects == ("attach",)
    for name in ("active", "decision-outcomes", "cycle-first", "sample-south"):
        key = f"tenant/raw/default/{'a' * 32}/{name}.txt"
        assert not re.fullmatch(source.match_pattern, key)
        assert re.fullmatch(secondary.match_pattern, key)
        assert not re.fullmatch(secondary.match_pattern, "other/" + key)
    assert not re.fullmatch(
        secondary.match_pattern, f"tenant/raw/default/{'a' * 32}/e2e-record.txt"
    )


def test_assistant_source_clock_has_a_single_pinned_entry() -> None:
    """A distinct test declaration must keep all causal admission thresholds."""
    plain = PipelineConfig.model_validate(
        pipeline_fixture("tenant", "pipeline")
    )
    timed = PipelineConfig.model_validate(
        pipeline_fixture("tenant", "pipeline", measured=True)
    )
    routes = PipelineRouteTable(timed)
    assert routes.entry_steps("e2e_measured") == ("infer",)
    assert routes.entry_steps("e2e_empirical") == ("empirical_infer",)
    source = next(x for x in timed.sources if x.id == "e2e_measured")
    assert source.parser == "json"
    assert source.ingestion_block == "infer"
    assert source.group_id == "default"
    assert source.ingestion is not None
    assert source.ingestion.symbol_key == "e2e.lifecycle::E2EEntity"
    assert source.ingestion.formats[0].media_type == "application/json"
    assert timed.pipeline[1:] == plain.pipeline[1:]
    prefix = f"tenant/raw/default/{'b' * 32}/"
    for name in ("e2e-record.json", "e2e-record-00.json", "e2e-record-35.json"):
        assert re.fullmatch(source.match_pattern, prefix + name)
    for name in (
        "e2e-record-36.json",
        "e2e-record-00.txt",
        "e2e-record-00.json/extra",
    ):
        assert not re.fullmatch(source.match_pattern, prefix + name)
    assert not re.fullmatch(
        source.match_pattern, "other" + prefix + "e2e-record-00.json"
    )
    assert not re.fullmatch(
        plain.sources[0].match_pattern, prefix + "e2e-record-00.json"
    )
