"""Verify that frontend release metadata stays inside its approved contract."""

import base64
import hashlib
import json
import string
import struct
import zlib
from pathlib import Path
from random import Random

import pytest
from galadril_plugin_runtime.frontend_package import main, package_frontend
from galadril_plugin_sdk import (
    AnalyticalDashboard,
    FrontendDescriptor,
    MarketplaceDescriptor,
    MarketplaceInstallation,
    PluginManifest,
)
from pydantic import ValidationError

_CAPABILITY = "fixture.algorithm.sample"


def _manifest(frontend: dict[str, object]) -> dict[str, object]:
    return {
        "id": "fixture",
        "version": "1.0.0",
        "capabilities": [
            {
                "id": _CAPABILITY,
                "plugin_id": "fixture",
                "plugin_version": "1.0.0",
                "kind": "algorithm",
                "targets": ["pipeline"],
                "step_type": "algorithm",
                "name": "Sample data",
                "description": "Sample neutral data.",
                "parameters_schema": {"type": "object"},
            }
        ],
        "bindings": {
            _CAPABILITY: {"pipeline": "galadril_plugins.fixture.Factory"}
        },
        "frontend": frontend,
    }


def _descriptor(**entry: object) -> dict[str, object]:
    return {
        "version": 1,
        "permission": "view",
        "actions": ["save"],
        "entries": [
            {
                "id": "sample",
                "kind": "settings",
                "title": "Sample settings",
                "route": "/settings/sample",
                "aliases": ["/extensions/sample/:reference"],
                "action": "save",
                "fields": [
                    {"id": "label", "label": "Label", "type": "text"},
                    {"id": "secret", "label": "Secret", "type": "password"},
                ],
                **entry,
            }
        ],
    }


def _analytics(**overrides: object) -> dict[str, object]:
    definition = {
        "version": 1,
        "title": "Analysis",
        "sources": [
            {
                "id": "sample",
                "label": "Samples",
                "grain": "observation",
                "input": {"kind": "events", "fields": ["category", "amount"]},
            }
        ],
        "fields": [
            {
                "id": "category",
                "label": "Category",
                "source": "sample",
                "kind": "text",
            },
            {
                "id": "amount",
                "label": "Amount",
                "source": "sample",
                "kind": "integer",
            },
        ],
        "measures": [
            {
                "id": "total",
                "label": "Total",
                "source": "sample",
                "field": "amount",
                "op": "sum",
            }
        ],
        "widgets": [
            {
                "id": "overview",
                "title": "Overview",
                "kind": "chart",
                "rows": ["category"],
                "columns": [],
                "measures": ["total"],
            }
        ],
        **overrides,
    }
    return {
        "version": 1,
        "permission": "view",
        "actions": [],
        "entries": [],
        "analytics": {
            "visualizations": ["chart"],
            "dashboards": [{"id": "analysis", "definition": definition}],
        },
    }


def test_analytics_only_release_roundtrips_without_an_action() -> None:
    source = _analytics()
    manifest = PluginManifest.model_validate(_manifest({_CAPABILITY: source}))
    declared = package_frontend(manifest, _CAPABILITY)
    assert declared.model_dump(mode="json", exclude_none=True) == source
    assert not declared.actions
    assert not declared.entries
    with pytest.raises(ValidationError):
        FrontendDescriptor.model_validate({**source, "analytics": None})


@pytest.mark.parametrize(
    "panel",
    [
        {"fields": []},
        {"measures": []},
        {
            "widgets": [
                {
                    "id": "a",
                    "kind": "chart",
                    "title": "Test",
                    "rows": ["category"],
                    "columns": [],
                    "measures": ["absent"],
                }
            ]
        },
        {
            "widgets": [
                {
                    "id": "a",
                    "kind": "table",
                    "title": "Test",
                    "rows": ["category"],
                    "columns": [],
                    "measures": ["total"],
                }
            ]
        },
        {
            "sources": [
                {
                    "id": "sample",
                    "label": "Samples",
                    "grain": "observation",
                    "input": {
                        "kind": "events",
                        "fields": ["category", "amount"],
                        "ids": ["a"],
                    },
                }
            ]
        },
        {"state": {}},
        {"title": "<script>"},
        {"component": "custom"},
        {"query": "select 1"},
        {"url": "https://example.test"},
        {"tenant_id": "tenant"},
        {"action": "execute"},
    ],
)
def test_analytics_rejects_unbound_or_executable_panels(
    panel: dict[str, object],
) -> None:
    with pytest.raises(ValidationError):
        FrontendDescriptor.model_validate(_analytics(**panel))


@pytest.mark.parametrize(
    ("op", "overrides"),
    [
        ("sum", {"field": "category"}),
        ("count", {"unit": "kg"}),
        ("distinct", {"role": "lower"}),
        ("mean", {"denominator": "amount"}),
        ("median", {"unit": "seconds"}),
        ("min", {"field": "absent"}),
        ("max", {"source": "other"}),
        ("ratio", {}),
        ("ratio", {"denominator": "category"}),
        ("ratio", {"denominator": "absent"}),
        ("ratio", {"denominator": "amount", "unit": "kg"}),
        ("sum", {"nonAdditive": ["category", "category"]}),
        ("mean", {"nonAdditive": ["absent"]}),
    ],
)
def test_analytics_rejects_incompatible_operands(
    op: str, overrides: dict[str, object]
) -> None:
    base = {
        "id": "total",
        "label": "Total",
        "source": "sample",
        "field": "amount",
    }
    with pytest.raises(ValidationError):
        FrontendDescriptor.model_validate(
            _analytics(measures=[{**base, "op": op, **overrides}])
        )


def test_plugin_ratios_use_compatible_units_at_the_same_grain() -> None:
    projection = {
        "id": "sample",
        "grain": "event",
        "label": "Samples",
        "input": {"kind": "events", "fields": ["category", "amount", "base"]},
    }
    value = {
        "id": "amount",
        "label": "Amount",
        "source": "sample",
        "kind": "decimal",
        "unit": "m",
    }
    category = {
        "id": "category",
        "label": "Group",
        "source": "sample",
        "kind": "text",
    }
    ratio = {
        "id": "total",
        "label": "Share",
        "source": "sample",
        "field": "amount",
        "op": "ratio",
        "denominator": "base",
        "unit": "1",
        "nonAdditive": ["category"],
    }

    def template(unit: str) -> dict[str, object]:
        return _analytics(
            sources=[projection],
            fields=[category, value, {**value, "id": "base", "unit": unit}],
            measures=[ratio],
        )

    FrontendDescriptor.model_validate(template("m"))
    with pytest.raises(ValidationError):
        FrontendDescriptor.model_validate(template("kg"))


def test_plugin_dimensions_and_drill_levels_are_unambiguous() -> None:
    level = {"id": "geo", "label": "Geography"}
    FrontendDescriptor.model_validate(
        _analytics(hierarchies=[{**level, "levels": ["category", "amount"]}])
    )
    for levels in (["category", "category"], ["category", "unknown"]):
        with pytest.raises(ValidationError):
            FrontendDescriptor.model_validate(
                _analytics(hierarchies=[{**level, "levels": levels}])
            )
    field = {
        "id": "category",
        "source": "sample",
        "kind": "text",
        "label": "A",
        "semantic": "origin",
    }
    for second in (field, {**field, "id": "amount", "kind": "integer"}):
        with pytest.raises(ValidationError):
            FrontendDescriptor.model_validate(
                _analytics(fields=[field, second])
            )


def test_only_semi_joins_may_start_from_a_multivalued_role() -> None:
    sources = [
        {
            "id": "sample",
            "label": "Samples",
            "grain": "pair",
            "input": {
                "kind": "instances",
                "fields": ["category=@role.first", "amount"],
            },
        },
        {
            "id": "sites",
            "label": "Sites",
            "grain": "site",
            "input": {"kind": "instances", "fields": ["site=@id"]},
        },
    ]
    fields = [
        {
            "id": "category",
            "label": "Category",
            "source": "sample",
            "kind": "relation",
            "many": True,
        },
        {
            "id": "amount",
            "label": "Amount",
            "source": "sample",
            "kind": "integer",
        },
        {"id": "site", "label": "Site", "source": "sites", "kind": "relation"},
    ]
    relation = {
        "id": "tags",
        "from": "category",
        "to": "site",
        "cardinality": "manyToMany",
    }
    FrontendDescriptor.model_validate(
        _analytics(sources=sources, fields=fields, relations=[relation])
    )
    for kind in ("manyToOne", "oneToOne"):
        with pytest.raises(ValidationError):
            FrontendDescriptor.model_validate(
                _analytics(
                    sources=sources,
                    fields=fields,
                    relations=[{**relation, "cardinality": kind}],
                )
            )


def test_source_projection_aliases_must_be_a_bijection() -> None:
    for candidate in ("category", "category=type", "category=@id"):
        for output in ("amount", "absent", "__proto__", "category"):
            source = {
                "id": "sample",
                "label": "Samples",
                "grain": "observation",
                "input": {
                    "kind": "events",
                    "fields": [candidate, f"{output}=value"],
                },
            }
            descriptor = _analytics(sources=[source])
            if output == "amount":
                model = FrontendDescriptor.model_validate(descriptor)
                assert (
                    FrontendDescriptor.model_validate_json(
                        model.model_dump_json(exclude_none=True)
                    )
                    == model
                )
            else:
                with pytest.raises(ValidationError):
                    FrontendDescriptor.model_validate(descriptor)


def test_local_route_survives_roundtrip() -> None:
    random = Random(82)
    alphabet = string.ascii_lowercase + string.digits + "_-"
    for tail_length in range(64):
        segment = random.choice(string.ascii_lowercase) + "".join(
            random.choices(alphabet, k=tail_length)
        )
        route = f"/extensions/{segment}/:resource"
        descriptor = FrontendDescriptor.model_validate(_descriptor(route=route))
        decoded = FrontendDescriptor.model_validate_json(
            descriptor.model_dump_json()
        )
        assert decoded == descriptor
        (entry,) = decoded.entries
        assert entry.route == route


@pytest.mark.parametrize(
    "route",
    [
        "https://example.test/config",
        "//example.test",
        "/extensions/../settings",
        "/extensions/%2e%2e",
        "/extensions/part?secret=true",
        "/extensions/part#secret",
        "/extensions/part/:id/:id",
        "/extensions/part\\outside",
        "/extensions/Part",
        "/settings/other",
        "/settings/sso",
        "/extensions/account",
        "/mail/sample",
    ],
)
def test_rejects_ambiguous_routes(route: str) -> None:
    for candidate in (_descriptor(route=route), _descriptor(aliases=[route])):
        with pytest.raises(ValidationError):
            FrontendDescriptor.model_validate(candidate)


def test_neutral_release_owns_the_settings_entry() -> None:
    source = _manifest({_CAPABILITY: _descriptor()})
    manifest = PluginManifest.model_validate(source)
    declared = manifest.frontend[_CAPABILITY]
    assert package_frontend(manifest, _CAPABILITY) == declared
    assert declared.model_dump(mode="json", exclude_none=True) == json.loads(
        declared.model_dump_json(exclude_none=True)
    )
    with pytest.raises(ValidationError, match="owned"):
        PluginManifest.model_validate(
            _manifest({"other.algorithm.sample": _descriptor()})
        )


def test_studio_settings_cannot_be_shadowed() -> None:
    with pytest.raises(ValidationError, match="Protected frontend route"):
        FrontendDescriptor.model_validate(
            _descriptor(id="sso", route="/settings/sso")
        )


def test_alias_cannot_shadow_the_same_route_pattern() -> None:
    with pytest.raises(ValidationError, match="Repeated frontend route"):
        FrontendDescriptor.model_validate(
            _descriptor(
                route="/extensions/sample/:id",
                aliases=["/extensions/sample/:name"],
            )
        )


def test_packaged_neutral_manifest_renders_declarative_approval(
    capsys: pytest.CaptureFixture[str],
) -> None:
    fixture_path = Path(__file__).parent / "fixtures/fixture/plugin.json"
    main([str(fixture_path), "fixture.algorithm.count"])
    descriptor = FrontendDescriptor.model_validate_json(capsys.readouterr().out)
    (entry,) = descriptor.entries
    assert entry.route == "/settings/sample-counter"
    assert entry.kind == "settings"


def test_requires_every_entry_action_to_be_declared() -> None:
    with pytest.raises(ValidationError, match="undeclared action"):
        FrontendDescriptor.model_validate(_descriptor(action="different"))


def test_resource_actions_and_result_labels_round_trip() -> None:
    field = {
        "id": "choice",
        "label": "Choose a resource",
        "type": "resource",
        "optionsAction": "resource_options",
    }
    descriptor = _descriptor(
        fields=[field],
        actionLabel="Apply selection",
        results=[{"id": "name", "label": "Resource name"}],
    )
    with pytest.raises(ValidationError, match="undeclared action"):
        FrontendDescriptor.model_validate(descriptor)

    descriptor["actions"] = ["save", "resource_options"]
    contract = FrontendDescriptor.model_validate(descriptor)
    encoded = contract.model_dump_json(by_alias=True)
    assert '"optionsAction":"resource_options"' in encoded
    assert '"actionLabel":"Apply selection"' in encoded
    assert FrontendDescriptor.model_validate_json(encoded) == contract

    field["id"] = "operation"
    with pytest.raises(ValidationError, match="reserved frontend identifier"):
        FrontendDescriptor.model_validate(descriptor)


@pytest.mark.parametrize(
    "descriptor",
    [
        _descriptor(renderer="trusted_module"),
        {**_descriptor(), "artifact_sha256": "a" * 64},
        _descriptor(html="<form>"),
        _descriptor(
            fields=[
                {
                    "id": "name",
                    "type": "text",
                    "label": "Name",
                    "onclick": "run",
                }
            ]
        ),
        _descriptor(title="Remote form https://example.test"),
    ],
)
def test_rejects_executable_or_external_presentation(
    descriptor: object,
) -> None:
    with pytest.raises(ValidationError):
        FrontendDescriptor.model_validate(descriptor)


def test_credential_actions_require_separate_host_prompt() -> None:
    opening = {
        "id": "config",
        "kind": "page",
        "title": "Configure",
        "target": "credential",
    }
    credential = {
        "id": "credential",
        "kind": "modal",
        "title": "Password",
        "action": "save",
        "fields": [{"id": "password", "type": "password", "label": "Password"}],
    }
    descriptor = {**_descriptor(), "entries": [opening, credential]}
    FrontendDescriptor.model_validate(descriptor)
    with pytest.raises(ValidationError, match="Invalid frontend child"):
        FrontendDescriptor.model_validate(
            {
                **descriptor,
                "entries": [
                    {**opening, "children": ["credential"]},
                    credential,
                ],
            }
        )
    with pytest.raises(ValidationError, match="requires an explicit action"):
        FrontendDescriptor.model_validate(
            {**descriptor, "entries": [opening, {**credential, "action": None}]}
        )


def test_rejects_undeclared_projected_conditions_and_cycles() -> None:
    source = {
        "id": "catalog",
        "kind": "page",
        "title": "Catalog",
        "target": "details",
        "results": [{"id": "can_edit", "label": "Can edit", "hidden": True}],
    }
    target = {
        "id": "details",
        "kind": "resource",
        "title": "Details",
        "when": {"field": "can_edit", "equals": True},
    }
    descriptor = {**_descriptor(), "entries": [source, target]}
    FrontendDescriptor.model_validate(descriptor)
    with pytest.raises(ValidationError, match="visibility condition"):
        FrontendDescriptor.model_validate(
            {**descriptor, "entries": [{**source, "results": []}, target]}
        )
    with pytest.raises(ValidationError, match="Cyclic frontend layout"):
        FrontendDescriptor.model_validate(
            {**descriptor, "entries": [source, {**target, "target": "catalog"}]}
        )


def _chunk(code: bytes, data: bytes = b"") -> bytes:
    return (
        len(data).to_bytes(4, "big")
        + code
        + data
        + (zlib.crc32(code + data) & 0xFFFFFFFF).to_bytes(4, "big")
    )


def _square_png(width: int, height: int) -> bytes:
    """Create one validated grayscale pixel or an oversized raster header."""
    header = struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", header)
        + _chunk(b"IDAT", zlib.compress(b"\x00\x80"))
        + _chunk(b"IEND")
    )


def _marketplace(image: bytes) -> dict[str, object]:
    return {
        "name": "Sample",
        "description": "Count records.",
        "publisher": "Fixture publisher",
        "origin": "community",
        "configurationRequired": True,
        "dataCategories": ["Observations"],
        "illustrations": [
            {
                "sha256": hashlib.sha256(image).hexdigest(),
                "alt": "Preview",
                "png": base64.b64encode(image).decode("ascii"),
            }
        ],
    }


def test_marketplace_validates_operator_metadata_and_inline_png() -> None:
    pixel = _square_png(1, 1)
    descriptor = MarketplaceDescriptor.model_validate(_marketplace(pixel))
    encoded = descriptor.model_dump_json()
    assert '"configurationRequired":true' in encoded
    assert '"dataCategories":["Observations"]' in encoded
    assert MarketplaceDescriptor.model_validate_json(encoded) == descriptor
    with pytest.raises(ValidationError, match="PNG signature or dimensions"):
        MarketplaceDescriptor.model_validate(_marketplace(_square_png(769, 1)))
    with pytest.raises(ValidationError, match="PNG structure"):
        MarketplaceDescriptor.model_validate(_marketplace(pixel[:-12]))
    with pytest.raises(ValidationError, match="frontend text"):
        MarketplaceDescriptor.model_validate(
            {**_marketplace(pixel), "readme": "Guide <a href='https://e.test'>"}
        )
    with pytest.raises(ValidationError, match="Extra inputs"):
        MarketplaceDescriptor.model_validate(
            {**_marketplace(pixel), "url": "https://e.test"}
        )


def _installation() -> dict[str, object]:
    return {
        "version": 1,
        "inputs": [
            {
                "id": "batch",
                "label": "Batch size",
                "type": "integer",
                "required": True,
                "min": 1,
                "max": 50,
            },
            {
                "id": "mode",
                "label": "Mode",
                "type": "select",
                "required": True,
                "options": ["Daily", "Hourly"],
            },
            {
                "id": "include_summary",
                "label": "Include summary",
                "type": "boolean",
                "required": False,
            },
            {
                "id": "display_name",
                "label": "Display name",
                "type": "text",
                "required": False,
            },
        ],
        "dependencies": [
            {"capabilityId": "fixture.input.records", "version": "1.0.0"}
        ],
        "outputs": ["Observation report"],
    }


def test_installation_parameters_round_trip_with_marketplace() -> None:
    wire = {**_marketplace(_square_png(1, 1)), "installation": _installation()}
    marketplace = MarketplaceDescriptor.model_validate(wire)
    encoded = marketplace.model_dump_json(exclude_none=True)
    assert '"capabilityId":"fixture.input.records"' in encoded
    decoded = MarketplaceDescriptor.model_validate_json(encoded)
    assert decoded == marketplace
    schema = decoded.installation
    assert schema is not None
    assert schema.validate_parameters({"batch": 42, "mode": "Daily"}) == {
        "batch": 42,
        "mode": "Daily",
    }
    configured = {
        "batch": 42,
        "mode": "Daily",
        "include_summary": False,
        "display_name": "Weather",
    }
    assert schema.validate_parameters(configured) == configured


@pytest.mark.parametrize(
    "values",
    [
        {"batch": 42},
        {"batch": True, "mode": "Daily"},
        {"batch": 42.0, "mode": "Daily"},
        {"batch": 99, "mode": "Daily"},
        {"batch": 42, "mode": "daily"},
        {"batch": 42, "mode": "Daily", "include_summary": 0},
        {"batch": 42, "mode": "Daily", "display_name": "é" * 65},
        {"batch": 42, "mode": "Daily", "display_name": "<em>Sample</em>"},
        {"batch": 42, "mode": "Daily", "api_key": "unknown"},
    ],
)
def test_rejects_parameters_outside_installation_contract(
    values: dict[str, object],
) -> None:
    schema = MarketplaceInstallation.model_validate(_installation())
    with pytest.raises(ValueError):
        schema.validate_parameters(values)


@pytest.mark.parametrize(
    "overrides",
    [
        {"id": "_broken"},
        {"id": "too-long"},
        {"id": "prototype"},
        {"id": "provider_password"},
        {"id": "client_secret"},
        {"required": "true"},
        {"min": True},
        {"min": 51},
        {"max": 1_000_001},
        {"type": "boolean"},
        {"default": 20},
    ],
)
def test_rejects_invalid_installation_input(
    overrides: dict[str, object],
) -> None:
    input_schema = {
        "id": "batch",
        "label": "Batch size",
        "type": "integer",
        "required": True,
        "min": 1,
        "max": 50,
    }
    with pytest.raises(ValidationError):
        MarketplaceInstallation.model_validate(
            {**_installation(), "inputs": [{**input_schema, **overrides}]}
        )


def test_installation_dependencies_are_exact_and_unique() -> None:
    source = _installation()
    dependency = {"capabilityId": "fixture.input.records", "version": "1.0.0"}
    rejected_documents: tuple[dict[str, object], ...] = (
        {
            **source,
            "dependencies": [dependency, {**dependency, "version": "2.0.0"}],
        },
        {**source, "dependencies": [{**dependency, "version": "*"}]},
        {
            **source,
            "dependencies": [
                {"id": "fixture.input.records", "version": "1.0.0"}
            ],
        },
        {"version": 1, "inputs": [], "dependencies": [], "outputs": []},
        {
            "version": 1,
            "inputs": [],
            "dependencies": [
                {"capabilityId": "fixture.input.records", "version": "1.0.0"}
            ],
        },
    )
    for rejected in rejected_documents:
        with pytest.raises(ValidationError):
            MarketplaceInstallation.model_validate(rejected)


def _process(**options: object) -> dict[str, object]:
    release = _analytics(
        sources=[
            {
                "id": "sample",
                "label": "Steps",
                "grain": "activity",
                "input": {
                    "kind": "pipeline",
                    "fields": [
                        "category=@table.activities.activity",
                        "amount=@table.activities.events",
                    ],
                },
            }
        ]
    )
    declaration = {
        "method": "fixture.analysis.Flow",
        "version": "1.0.0",
        "roles": [
            {"role": "event", "field": "identifier", "optional": False},
            {"role": "resource", "field": "agent", "optional": True},
        ],
        "parameters": {
            "required": "A,B",
            "wait_limit_ms": 12,
            "no_rework": True,
        },
        "transitions": [{"source": "A", "target": "B"}],
        **options,
    }
    template = FrontendDescriptor.model_validate(release)
    assert template.analytics
    return {
        **release,
        "analytics": {
            "visualizations": ["chart"],
            "dashboards": [
                {
                    "id": "analysis",
                    "definition": template.analytics.dashboards[
                        0
                    ].definition.model_dump(mode="json", exclude_none=True),
                    "process": declaration,
                }
            ],
        },
    }


def test_process_release_compiles_only_ordered_roles_and_settings() -> None:
    source = _process()
    manifest = PluginManifest.model_validate(_manifest({_CAPABILITY: source}))
    declared = package_frontend(manifest, _CAPABILITY)
    assert declared.model_dump(mode="json", exclude_none=True) == source
    assert declared.analytics
    process = declared.analytics.dashboards[0].process
    assert process
    assert process.features() == ("identifier", "agent")
    assert process.discovery_parameters() == {
        "expected": "A>B",
        "optional": "resource",
        "required": "A,B",
        "wait_limit_ms": 12,
        "no_rework": True,
    }


@pytest.mark.parametrize(
    "invalid",
    [
        {"method": "run()"},
        {"version": "latest"},
        {"parameters": {f"p{i}": i for i in range(15)}},
        {"run": "secret"},
        {"parameters": {"expected": "A>B"}},
        {"parameters": {"optional": "other"}},
        {"parameters": {"x": "data:payload"}},
        {"parameters": {"x": 2**54}},
        {"parameters": {"x": None}},
        {"parameters": {"x": float("inf")}},
        {"roles": []},
        {"roles": [{"role": "a", "field": "a", "optional": True}]},
        {"roles": [{"role": "a", "field": "a", "optional": False}] * 2},
        {"transitions": [{"source": "A", "target": "B"}] * 2},
        {"transitions": [{"source": "A,C", "target": "B"}]},
        {"transitions": [{"source": "A", "target": "B" * 128}]},
    ],
)
def test_process_release_rejects_ambiguous_or_executable_contracts(
    invalid: dict[str, object],
) -> None:
    with pytest.raises(ValidationError):
        FrontendDescriptor.model_validate(_process(**invalid))


def test_decision_measure_keeps_its_evaluated_role() -> None:
    def definition(
        role: str, table: str = "decision_metrics"
    ) -> dict[str, object]:
        return _analytics(
            measures=[
                {
                    "id": "total",
                    "label": "Prediction error",
                    "source": "sample",
                    "field": "amount",
                    "op": "mean",
                    "role": role,
                }
            ],
            sources=[
                {
                    "id": "sample",
                    "label": "Evaluation",
                    "grain": "unit",
                    "input": {
                        "kind": "pipeline",
                        "fields": [
                            f"category=@table.{table}.arm",
                            f"amount=@table.{table}.mae",
                        ],
                    },
                }
            ],
        )

    FrontendDescriptor.model_validate(definition("evaluated"))
    for role in ("observed", "simulated", "causal"):
        with pytest.raises(ValidationError):
            FrontendDescriptor.model_validate(definition(role))
    for table in ("edges", "a" * 32 + ".decision_metrics"):
        with pytest.raises(ValidationError):
            FrontendDescriptor.model_validate(definition("evaluated", table))


def test_scenario_release_selects_one_simulated_grain() -> None:
    def definition(table: str, role: str = "simulated") -> dict[str, object]:
        return _analytics(
            measures=[
                {
                    "id": "total",
                    "label": "Mean",
                    "source": "sample",
                    "field": "amount",
                    "op": "mean",
                    "role": role,
                }
            ],
            sources=[
                {
                    "id": "sample",
                    "label": "Outcomes",
                    "grain": "scenario",
                    "input": {
                        "kind": "pipeline",
                        "fields": [
                            "category=@table.scenario_outcomes.scenario",
                            f"amount=@table.{table}.mean",
                        ],
                    },
                }
            ],
        )

    FrontendDescriptor.model_validate(definition("scenario_outcomes"))
    with pytest.raises(ValidationError):
        FrontendDescriptor.model_validate(
            definition("scenario_outcomes", "observed")
        )
    with pytest.raises(ValidationError):
        FrontendDescriptor.model_validate(definition("scenario_trajectory"))


def test_analysis_template_pins_a_single_node() -> None:
    key = "a" * 32
    for peer in (key, "b" * 32):
        source = _analytics(
            sources=[
                {
                    "id": "sample",
                    "label": "Steps",
                    "grain": "activity",
                    "input": {
                        "kind": "pipeline",
                        "fields": [
                            f"category=@table.{key}.steps.activity",
                            f"amount=@table.{peer}.steps.events",
                        ],
                    },
                }
            ]
        )
        if key == peer:
            FrontendDescriptor.model_validate(source)
        else:
            with pytest.raises(ValidationError):
                FrontendDescriptor.model_validate(source)


def test_declared_process_requires_a_table_projection() -> None:
    descriptor = FrontendDescriptor.model_validate(_process())
    assert descriptor.analytics
    dashboard = descriptor.analytics.dashboards[0]
    unbound = FrontendDescriptor.model_validate(_analytics())
    assert unbound.analytics
    with pytest.raises(ValidationError):
        AnalyticalDashboard(
            id=dashboard.id,
            definition=unbound.analytics.dashboards[0].definition,
            process=dashboard.process,
        )


@pytest.mark.parametrize(
    "kind,column",
    [
        ("events", "@table.steps.events"),
        ("pipeline", "@table.cost.events"),
        ("pipeline", "@table.steps"),
        ("pipeline", "@finding.value"),
        ("pipeline", "@table.steps.x.y"),
        ("pipeline", "@table.steps.3"),
    ],
)
def test_projection_rejects_mixed_result_grains(kind: str, column: str) -> None:
    with pytest.raises(ValidationError):
        FrontendDescriptor.model_validate(
            _analytics(
                sources=[
                    {
                        "id": "sample",
                        "label": "Steps",
                        "grain": "activity",
                        "input": {
                            "kind": kind,
                            "fields": [
                                "category=@table.steps.activity",
                                f"amount={column}",
                            ],
                        },
                    }
                ]
            )
        )


@pytest.mark.parametrize(
    "kind,column,accepted",
    [
        ("causal", "amount=@study.samples", True),
        ("causal", "amount=observation_count", False),
        ("causal", "amount=@study.intervention_secret", False),
        ("events", "amount=@study.samples", False),
    ],
)
def test_study_plugin_projection_is_inert_and_single_grained(
    kind: str, column: str, accepted: bool
) -> None:
    release = _analytics(
        sources=[
            {
                "id": "sample",
                "label": "Evidence",
                "grain": "study_record",
                "input": {
                    "kind": kind,
                    "fields": ["category=@study.status", column],
                },
            }
        ]
    )
    if not accepted:
        with pytest.raises(ValueError):
            FrontendDescriptor.model_validate(release)
        return
    manifest = PluginManifest.model_validate(_manifest({_CAPABILITY: release}))
    assert (
        package_frontend(manifest, _CAPABILITY).model_dump(
            mode="json", exclude_none=True
        )
        == release
    )


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__]))


@pytest.mark.parametrize(
    "action", ["consent_begin", "consent_complete", "consent_providers"]
)
def test_reserved_consent_actions_cannot_be_bound_to_fields(
    action: str,
) -> None:
    descriptor = _descriptor(action=action)
    descriptor["actions"] = [action]
    with pytest.raises(ValidationError, match="Host consent"):
        FrontendDescriptor.model_validate(descriptor)


def _business_context() -> dict[str, object]:
    return {
        "version": 1,
        "ontology_id": "fixture.assets",
        "roots": ["Asset"],
        "model_fields": {"Asset": ["category"]},
        "relations": ["Assignment"],
        "documents": True,
        "max_nodes": 12,
        "vault": [
            {"slot": "token", "kind": "credential", "purposes": ["service_use"]}
        ],
    }


def test_only_reviewed_deductions_can_be_selected() -> None:
    question: dict[str, object] = {
        "root": "Asset",
        "name": "canReach",
        "program": "Paths",
        "predicate": "Reach",
        "arguments": ["A", "C"],
    }

    def parse(*questions: dict[str, object]) -> FrontendDescriptor:
        context = {**_business_context(), "model_questions": list(questions)}
        return FrontendDescriptor.model_validate(
            {**_descriptor(), "business_context": context}
        )

    approved = parse(question)
    assert approved.business_context is not None
    assert approved.business_context.model_questions[0].name == "canReach"
    with pytest.raises(ValidationError):
        parse(question, question)
    changes: tuple[dict[str, object], ...] = (
        {"root": "Assignment"},
        {"name": "category"},
        {"name": "token"},
        {"arguments": []},
        {"proof": "opaque"},
    )
    for change in changes:
        with pytest.raises(ValidationError):
            parse({**question, **change})


def test_business_context_requires_a_packaged_ontology() -> None:
    descriptor = {**_descriptor(), "business_context": _business_context()}
    source = _manifest({_CAPABILITY: descriptor})
    with pytest.raises(ValidationError, match="packaged ontology"):
        PluginManifest.model_validate(source)
    source["ontologies"] = [
        {
            "id": "fixture.assets",
            "version": "1.0.0",
            "name": "Assets",
            "files": ["assets.gol"],
        }
    ]
    manifest = PluginManifest.model_validate(source)
    packaged = package_frontend(manifest, _CAPABILITY)
    context = packaged.business_context
    assert context is not None
    (requirement,) = context.vault
    assert requirement.retention_days == 30
    wire = packaged.model_dump_json(exclude_none=True, exclude_defaults=True)
    assert FrontendDescriptor.model_validate_json(wire) == packaged
    assert "business_context" not in FrontendDescriptor.model_validate(
        _descriptor()
    ).model_dump_json(exclude_none=True)


@pytest.mark.parametrize(
    "change",
    [
        {"version": True},
        {"version": 2},
        {"ontology_id": "a..b"},
        {"roots": []},
        {"roots": ["Foreign.Asset"]},
        {"roots": ["Asset", "Asset"]},
        {"model_fields": {"Assignment": ["category"]}},
        {"model_fields": {"Asset": ["category", "category"]}},
        {"model_fields": {"Asset": ["token"]}},
        {"model_fields": {"Asset": ["tenant_id"]}},
        {"model_fields": {"Asset": ["actorId"]}},
        {"model_fields": {"Asset": []}},
        {"relations": ["Asset"]},
        {"relations": [f"Assignment{index}" for index in range(65)]},
        {"documents": 1},
        {"max_nodes": 0},
        {"max_nodes": 65},
        {"max_nodes": True},
        {"workspace_id": "forged"},
    ],
)
def test_business_context_is_closed_and_bounded(
    change: dict[str, object],
) -> None:
    context = {**_business_context(), **change}
    with pytest.raises(ValidationError):
        FrontendDescriptor.model_validate(
            {**_descriptor(), "business_context": context}
        )


@pytest.mark.parametrize(
    "change",
    [
        {"slot": "tenant_id"},
        {"kind": "unknown"},
        {"purposes": []},
        {"purposes": ["arbitrary"]},
        {"purposes": ["export", "export"]},
        {"retention_days": 0},
        {"retention_days": 366},
        {"retention_days": True},
        {"value": "forbidden"},
    ],
)
def test_vault_accepts_requirements_only(change: dict[str, object]) -> None:
    slot: dict[str, object] = {
        "slot": "token",
        "kind": "secret",
        "purposes": ["create"],
    }
    context = {**_business_context(), "vault": [{**slot, **change}]}
    with pytest.raises(ValidationError):
        FrontendDescriptor.model_validate(
            {**_descriptor(), "business_context": context}
        )


def test_vault_preserves_slot_identity_and_limits() -> None:
    slots = [
        {
            "slot": f"token_{index}",
            "kind": "credential",
            "purposes": ["service_use"],
        }
        for index in range(33)
    ]
    for count in range(33):
        context = {**_business_context(), "vault": slots[:count]}
        descriptor = FrontendDescriptor.model_validate(
            {**_descriptor(), "business_context": context}
        )
        wire = descriptor.model_dump_json(
            exclude_none=True, exclude_defaults=True
        )
        assert FrontendDescriptor.model_validate_json(wire) == descriptor
    for rejected in (slots, slots[:1] * 2):
        with pytest.raises(ValidationError):
            FrontendDescriptor.model_validate(
                {
                    **_descriptor(),
                    "business_context": {
                        **_business_context(),
                        "vault": rejected,
                    },
                }
            )
