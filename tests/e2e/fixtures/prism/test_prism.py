"""Discover a neutral package and exercise the real proposal worker."""

import pytest
from galadril_plugin_runtime import PluginRegistry
from galadril_plugin_runtime.registry import PluginExecutionError
from galadril_plugin_sdk import FrontendAnalytics
from galadril_plugin_sdk.instances import InstanceProposal
from prism_host import (
    CAPABILITY,
    approved_catalog,
    business_context,
    ontology_source,
    propose,
)
from pydantic import JsonValue, TypeAdapter


def test_discovery_and_isolated_proposal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GALADRIL_PLUGIN_ALLOWLIST", "prism")
    registry = PluginRegistry.discover()
    assert not registry.unavailable
    (package,) = registry.ontology_packages()
    assert package["id"] == business_context().ontology_id
    assert package["files"] == [
        {"path": "samples.gol", "text": ontology_source()}
    ]
    (capability,) = registry.catalog.capabilities
    assert capability.id == CAPABILITY
    catalog = TypeAdapter(dict[str, list[dict[str, JsonValue]]]).validate_json(
        approved_catalog()
    )
    (release,) = catalog["capabilities"]
    assert release["capability_id"] == capability.id
    descriptor = release["frontend"]
    assert isinstance(descriptor, dict)
    assert descriptor["business_context"] == business_context().model_dump(
        mode="json", exclude_defaults=True
    )
    templates = FrontendAnalytics.model_validate(descriptor["analytics"])
    assert templates.visualizations == ("pivot",)
    (dashboard,) = templates.dashboards
    assert dashboard.id == "sample-pairs"
    (source,) = dashboard.definition.sources
    assert source.input.model_dump(mode="json") == {
        "kind": "instances",
        "fields": ["pair_id=@id", "left=@role.first", "right=@role.second"],
    }
    (widget,) = dashboard.definition.widgets
    assert widget.rows == ("left",)
    assert widget.measures == ("observations",)
    document = "b" * 32
    result = propose(
        {"code": "A", "title": "  Blue   sample  ", "document": document},
        "b" * 64,
    )
    outputs = result["algorithm_results"]
    assert isinstance(outputs, dict)
    sample = InstanceProposal.model_validate_json(
        TypeAdapter(JsonValue).dump_json(outputs["sample"])
    )
    assert sample.symbol == "Sample"
    assert sample.body.fields == {"code": "A", "title": "Blue sample"}
    assert sample.body.documents == (document,)
    (assertion,) = sample.body.assertions
    assert assertion.field == "title" and assertion.document == document


@pytest.mark.parametrize(
    "invalid",
    [
        {"code": "A", "title": " ", "document": "b" * 32},
        {"code": "A", "title": "red", "document": "x"},
        {"code": "A", "title": "red", "document": "b" * 32, "owner": "caller"},
    ],
)
def test_reject_invalid_observation(invalid: dict[str, JsonValue]) -> None:
    with pytest.raises(PluginExecutionError):
        propose(invalid, "b" * 64)


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__]))
