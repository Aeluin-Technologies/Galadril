"""Unit tests for deterministic streaming route compilation."""

import json
from itertools import permutations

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
from galadril_pipeline.routing import PipelineRouteTable, RouteCompilationError
from pydantic import JsonValue, TypeAdapter


def _source(identifier: str = "raw") -> Source:
    """Builds a compact valid source fixture."""
    return Source(
        id=identifier,
        topic="raw",
        match_pattern=".*",
        schema_path="schema.avsc",
    )


@pytest.mark.parametrize(
    ("active", "replay", "expected"),
    [
        (False, False, ("store",)),
        (True, False, ("store", "study")),
        (True, True, ("store",)),
    ],
)
def test_reviewed_investigation_routes(
    active: bool, replay: bool, expected: tuple[str, ...]
) -> None:
    routes = PipelineRouteTable(
        PipelineConfig.model_validate(
            {
                "name": "demo",
                "sources": [_source().model_dump()],
                "pipeline": [
                    {
                        "type": "inference",
                        "step": "infer",
                        "model": "test",
                        "input_from": ["raw"],
                        "params": {
                            "partition": {"discovery": {"series": "screen"}},
                            "investigate": True,
                        },
                    },
                    {"type": "sink", "step": "store", "input_from": ["infer"]},
                    {
                        "type": "causal",
                        "step": "study",
                        "input_from": ["infer"],
                    },
                ],
            }
        )
    )
    report = {
        "investigate": True,
        "discovery": {"findings": [{"active": active}]},
        **({"parent_run": "e" * 64} if replay else {}),
    }
    output = TypeAdapter(dict[str, JsonValue]).validate_python(
        {
            "data": {"prediction": {"partition": report}},
            "record": {"gol_value": {"partition_report": json.dumps(report)}},
        }
    )
    assert routes.successors("infer", output) == expected
    with pytest.raises(RouteCompilationError):
        routes.successors("infer", {**output, "record": {}})


def test_source_roundtrip_preserves_parser_semantics_and_ingestion_selectors() -> (
    None
):
    source = Source.model_validate(
        {
            "id": "mail",
            "topic": "raw",
            "match_pattern": ".*",
            "schema_path": "text.avsc",
            "parser": "text",
            "source_kind": "email",
            "group_id": "email",
            "content_types": ["text/plain"],
        }
    )
    assert source.parser == "text"
    assert source.source_kind == "email"
    assert source.model_dump()["group_id"] == "email"


def _branch_config() -> PipelineConfig:
    return PipelineConfig.model_validate(
        {
            "name": "mail",
            "sources": [_source().model_dump()],
            "pipeline": [
                {
                    "step": "classify",
                    "type": "route",
                    "input_from": ["raw"],
                    "routing": "regex",
                    "branches": {"legal": ["law"], "other": ["archive"]},
                },
                {"step": "law", "type": "sink", "input_from": ["classify"]},
                {"step": "archive", "type": "sink", "input_from": ["classify"]},
            ],
        }
    )


@pytest.mark.parametrize("strategy", ["regex", "slm"])
def test_route_strategy_is_native_and_does_not_require_a_plugin(
    strategy: str,
) -> None:
    step = PipelineStep.model_validate(
        {
            "step": "choose",
            "type": "route",
            "routing": strategy,
            "input_from": ["raw"],
            "branches": {"chosen": ["sink"]},
        }
    )
    assert step.capability_id is None
    assert step.model_dump(mode="json")["routing"] == strategy


@pytest.mark.parametrize(
    "update",
    [
        {"routing": "unknown"},
        {"routing": None},
        {"capability_id": "routing.route.regex"},
        {"type": "sink", "branches": {}},
    ],
)
def test_route_configuration_cannot_be_reinterpreted_as_a_plugin(
    update: dict[str, object],
) -> None:
    definition = {
        "step": "choose",
        "type": "route",
        "routing": "regex",
        "input_from": ["raw"],
        "branches": {"chosen": ["sink"]},
    }
    with pytest.raises(ValueError):
        PipelineStep.model_validate(definition | update)


def test_selected_branches_never_fan_out_to_unselected_destinations() -> None:
    routes = PipelineRouteTable(_branch_config())
    assert routes.successors("classify", {"branch": "legal"}) == ("law",)
    assert routes.successors("classify", {"branch": "other"}) == ("archive",)
    with pytest.raises(RouteCompilationError):
        routes.successors("classify", {"branch": "injected"})
    with pytest.raises(RouteCompilationError):
        routes.successors("classify", {})


@pytest.mark.parametrize("targets", [["missing"], ["raw"], []])
def test_branch_destinations_must_be_declared_immediate_consumers(
    targets: list[str],
) -> None:
    config = _branch_config()
    step = config.pipeline[0]
    step.branches["legal"] = targets
    with pytest.raises(RouteCompilationError):
        PipelineRouteTable(config)


def test_route_table_separates_event_and_timer_edges() -> None:
    """Cron steps must start from timers rather than every upstream event."""
    config = PipelineConfig(
        name="vision",
        sources=[_source()],
        pipeline=[
            PipelineStep(
                step="infer",
                type=StepType.INFERENCE,
                model="models.FaceModel",
                input_from=["raw"],
            ),
            PipelineStep(
                step="sink",
                type=StepType.SINK,
                input_from=["infer"],
            ),
            PipelineStep(
                step="causal",
                type=StepType.CAUSAL,
                input_from=["sink"],
                params=StepParams(
                    trigger=TriggerType.CRON,
                    cron="0 * * * *",
                ),
            ),
        ],
    )

    routes = PipelineRouteTable(config)

    assert routes.entry_steps("raw") == ("infer",)
    assert routes.route("infer").resource_class is ResourceClass.GPU
    assert routes.route("infer").downstream == ("sink",)
    assert routes.route("sink").downstream == ()
    assert routes.scheduled_steps == ("causal",)


def test_route_table_keeps_on_demand_causal_work_off_the_stream() -> None:
    """A causal command must wait for the completed entity history."""
    config = PipelineConfig(
        name="vision",
        sources=[_source()],
        pipeline=[
            PipelineStep(
                step="sink",
                type=StepType.SINK,
                input_from=["raw"],
            ),
            PipelineStep(
                step="causal",
                type=StepType.CAUSAL,
                input_from=["sink"],
                params=StepParams(trigger=TriggerType.ON_DEMAND),
            ),
        ],
    )

    routes = PipelineRouteTable(config)

    assert routes.route("sink").downstream == ()
    assert routes.route("causal").resource_class is ResourceClass.CAUSAL
    assert routes.route("causal").scheduled is True
    assert routes.scheduled_steps == ()


def test_route_table_rejects_implicit_streaming_join() -> None:
    """Requires stateful join semantics rather than racing two input events."""
    config = PipelineConfig(
        name="join",
        sources=[_source("left"), _source("right")],
        pipeline=[
            PipelineStep(
                step="sink",
                type=StepType.SINK,
                input_from=["left", "right"],
            )
        ],
    )

    with pytest.raises(RouteCompilationError, match="explicit stateful join"):
        PipelineRouteTable(config)


def test_explicit_union_forwards_each_input_without_an_implicit_join() -> None:
    config = PipelineConfig.model_validate(
        {
            "name": "Union",
            "sources": [_source("a").model_dump(), _source("b").model_dump()],
            "pipeline": [
                {
                    "step": "union",
                    "type": "forward",
                    "input_from": ["a", "b"],
                    "params": {"merge": "union"},
                }
            ],
        }
    )
    routes = PipelineRouteTable(config)
    assert routes.entry_steps("a") == ("union",)
    assert routes.entry_steps("b") == ("union",)
    assert routes.route("union").dependencies == ("a", "b")


@pytest.mark.parametrize("repeated_input", ["a", "b", " a "])
def test_explicit_union_compiles_repeated_edges_only_once(
    repeated_input: str,
) -> None:
    """Published unions retain one route per source in first-seen order."""
    config = PipelineConfig.model_validate(
        {
            "name": "Union",
            "sources": [_source("a").model_dump(), _source("b").model_dump()],
            "pipeline": [
                {
                    "step": "union",
                    "type": "forward",
                    "input_from": ["a", "b", repeated_input],
                    "params": {"merge": "union"},
                }
            ],
        }
    )

    routes = PipelineRouteTable(config)

    assert routes.entry_steps("a") == ("union",)
    assert routes.entry_steps("b") == ("union",)
    assert routes.route("union").dependencies == ("a", "b")


@pytest.mark.parametrize(
    ("first", "second", "third"), list(permutations(("z", "a", "m")))
)
def test_union_repetition_preserves_each_first_occurrence(
    first: str,
    second: str,
    third: str,
) -> None:
    """Check every input order against a differently ordered source catalog."""
    config = PipelineConfig.model_validate(
        {
            "name": "Union",
            "sources": [_source(name).model_dump() for name in ("a", "m", "z")],
            "pipeline": [
                {
                    "step": "union",
                    "type": "forward",
                    "input_from": [first, second, first, third, second],
                    "params": {"merge": "union"},
                }
            ],
        }
    )

    routes = PipelineRouteTable(config)

    assert routes.route("union").dependencies == (first, second, third)
    for source in (first, second, third):
        assert routes.entry_steps(source) == ("union",)


def test_completed_upstream_result_has_one_successor_per_union_edge() -> None:
    config = PipelineConfig.model_validate(
        {
            "name": "Union",
            "sources": [_source().model_dump()],
            "pipeline": [
                {"step": "upstream", "type": "forward", "input_from": ["raw"]},
                {
                    "step": "union",
                    "type": "forward",
                    "input_from": ["upstream", "raw", "upstream"],
                    "params": {"merge": "union"},
                },
            ],
        }
    )

    routes = PipelineRouteTable(config)

    assert routes.entry_steps("raw") == ("upstream", "union")
    assert routes.successors("upstream", {}) == ("union",)


def test_filter_must_produce_an_explicit_boolean_decision() -> None:
    config = PipelineConfig.model_validate(
        {
            "name": "Filter",
            "sources": [_source().model_dump()],
            "pipeline": [
                {
                    "step": "filter",
                    "type": "filter",
                    "input_from": ["raw"],
                    "params": {
                        "conditions": [
                            {
                                "field": "subject",
                                "operator": "contains",
                                "value": "Invoice",
                            }
                        ]
                    },
                },
                {"step": "reply", "type": "sink", "input_from": ["filter"]},
            ],
        }
    )
    routes = PipelineRouteTable(config)
    assert routes.successors("filter", {"filter_accepted": False}) == ()
    assert routes.successors("filter", {"filter_accepted": True}) == ("reply",)
    with pytest.raises(RouteCompilationError):
        routes.successors("filter", {})


def test_business_conditions_match_body_without_metadata_and_missing_fields_fail_closed() -> (
    None
):
    from galadril_pipeline.config.conditions import ConditionParams

    rules = ConditionParams.model_validate(
        {
            "conditions": [
                {"field": "body", "operator": "contains", "value": "invoice"}
            ]
        }
    )
    assert rules.matches({"record": {"raw_payload": {"content": "Invoice 42"}}})
    negative = ConditionParams.model_validate(
        {
            "conditions": [
                {
                    "field": "sender",
                    "operator": "not_equals",
                    "value": "alice@example.org",
                }
            ]
        }
    )
    assert not negative.matches({"record": {"raw_payload": {"metadata": {}}}})


@pytest.mark.parametrize("operator", ["equals", "not_equals"])
def test_business_conditions_validate_all_candidates_before_accepting(
    operator: str,
) -> None:
    from galadril_pipeline.config.conditions import ConditionParams

    rule = {
        "field": "recipient",
        "operator": operator,
        "value": "alice@example.org",
    }
    conditions = ConditionParams.model_validate({"conditions": [rule]})

    assert not conditions.matches(
        {
            "record": {
                "raw_payload": {
                    "metadata": {
                        "condition_fields_v1": {
                            "recipient": ["alice@example.org", 42]
                        }
                    }
                }
            }
        }
    )


def test_condition_fields_are_explicit_and_never_resolve_arbitrary_paths() -> (
    None
):
    from galadril_pipeline.config.conditions import ConditionParams

    rule = {"field": "station", "operator": "equals", "value": "Nord"}
    conditions = ConditionParams.model_validate({"conditions": [rule]})
    assert conditions.matches(
        {
            "record": {
                "raw_payload": {
                    "metadata": {"condition_fields_v1": {"station": ["nord"]}}
                }
            }
        }
    )
    assert not conditions.matches(
        {"record": {"raw_payload": {"metadata": {"station": "nord"}}}}
    )
    for field in ("metadata.station", "/station", "a" * 65, "__class__"):
        with pytest.raises(ValueError):
            ConditionParams.model_validate(
                {"conditions": [{**rule, "field": field}]}
            )


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "--import-mode=importlib"]))
