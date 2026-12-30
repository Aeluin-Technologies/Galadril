"""Scientific metadata must select exactly one packaged transfer contract."""

from pathlib import Path
from unittest import TestCase, main

from galadril_pipeline.capabilities import CapabilityCatalog
from galadril_plugin_sdk import (
    PluginManifest,
    ScientificContract,
    ScientificOperation,
    scientific_providers,
)
from pydantic import JsonValue, TypeAdapter, ValidationError

EXAMPLE = Path(__file__).parent / "examples/science/plugin.json"


class ScienceTest(TestCase):
    """Check release binding and closed metadata before provider dispatch."""

    def test_wire_schema(self) -> None:
        path = Path(__file__).with_name("science-v1.schema.json")
        schema = TypeAdapter(dict[str, JsonValue]).validate_json(
            path.read_bytes()
        )
        self.assertEqual(schema, ScientificContract.model_json_schema())

    def test_all_operations_round_trip_and_pin_the_same_release(self) -> None:
        text = EXAMPLE.read_text(encoding="utf-8")
        for operation in ScientificOperation:
            with self.subTest(operation=operation):
                manifest = PluginManifest.model_validate_json(
                    text.replace('"forecast"', f'"{operation}"')
                )
                catalog = CapabilityCatalog(capabilities=manifest.capabilities)
                (entry,) = scientific_providers(
                    CapabilityCatalog.model_validate_json(
                        catalog.model_dump_json()
                    )
                )
                self.assertIs(entry.operation, operation)
                self.assertEqual(entry.symbol_key, "weather.core::Forecast")
                step = manifest.scientific_step(
                    entry.capability.id, step="predict", input_from=("rain",)
                )
                self.assertEqual(step.capability_id, "weather.forecast")
                self.assertEqual(step.capability_version, "1.0.0")
                self.assertTrue(step.ontology_required)
                self.assertEqual(
                    step.params.model_extra,
                    {"gol_transfer_symbol_key": "weather.core::Forecast"},
                )

    def test_legacy_and_missing_providers(self) -> None:
        manifest = PluginManifest.model_validate_json(EXAMPLE.read_bytes())
        (item,) = manifest.capabilities
        schema = dict(item.parameters_schema)
        del schema["x-galadril-science"]
        legacy = PluginManifest.model_validate(
            {
                **manifest.model_dump(),
                "capabilities": [
                    {**item.model_dump(), "parameters_schema": schema}
                ],
            }
        )
        catalog = CapabilityCatalog(capabilities=legacy.capabilities)
        self.assertFalse(scientific_providers(catalog))
        for name in ("weather.forecast", "other.forecast"):
            with self.assertRaises(ValueError):
                legacy.scientific_step(name, step="predict", input_from=())

    def test_rejects_unavailable_or_ambiguous_packages_and_direct_code(
        self,
    ) -> None:
        manifest = PluginManifest.model_validate_json(EXAMPLE.read_bytes())
        (package,) = manifest.ontologies
        cases: tuple[dict[str, object], ...] = (
            {"ontologies": []},
            {
                "ontologies": [
                    package,
                    {**package.model_dump(), "id": "other.core"},
                ]
            },
            {
                "ontologies": [
                    {**package.model_dump(), "requires_plugins": {"other": "1"}}
                ]
            },
            {
                "bindings": {
                    "weather.forecast": {
                        "pipeline": "galadril_plugins.weather.handlers.Factory"
                    }
                }
            },
        )
        for changes in cases:
            with (
                self.subTest(changes=changes),
                self.assertRaises(ValidationError),
            ):
                PluginManifest.model_validate(
                    {**manifest.model_dump(), **changes}
                )

    def test_denies_invalid_metadata_and_dangling_contracts(self) -> None:
        text = EXAMPLE.read_text(encoding="utf-8")
        for old, new in (
            ('"forecast"', '"execute"'),
            ('"forecast"', '"forecast", "url": "https://example.org"'),
            ('"target": "Forecast"', '"target": "Observation"'),
            ('"weather.core::Forecast"', '"weather.core::Other"'),
            ('"required", "targets"', '"optional", "targets"'),
            ('"weather.core"', '"another.core"'),
            ('"additionalProperties": false', '"additionalProperties": true'),
        ):
            with self.subTest(old=old, new=new):
                self.assertIn(old, text)
                with self.assertRaises(ValidationError):
                    PluginManifest.model_validate_json(
                        text.replace(old, new, 1)
                    )


if __name__ == "__main__":
    main()
