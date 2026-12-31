"""Private discovery never imports handler code or authorizes execution."""

from unittest import TestCase, main

from amarth.cooperation.catalog import select
from galadril_pipeline.capabilities import CapabilityCatalog
from galadril_plugin_sdk.science import ScientificOperation

CATALOG = b"""{"capabilities":[{
"id":"weather.forecast","plugin_id":"weather","plugin_version":"1.0.0",
"kind":"algorithm","targets":["pipeline"],"step_type":"algorithm",
"name":"Persistence","description":"Carry forward.",
"parameters_schema":{"type":"object","additionalProperties":false,
"x-galadril-science":{"operation":"forecast","ontology_id":"weather.core","target":"Forecast"}}
}]}"""


class CatalogTest(TestCase):
    def test_exact_release(self) -> None:
        catalog = CapabilityCatalog.model_validate_json(CATALOG)

        def lookup(
            c: CapabilityCatalog,
            version: str = "1.0.0",
            key: str = "weather.core::Forecast",
            operation: ScientificOperation = ScientificOperation.FORECAST,
        ) -> bool:
            return (
                select(
                    c,
                    identifier="weather.forecast",
                    version=version,
                    symbol=key,
                    operation=operation,
                )
                is not None
            )

        self.assertTrue(lookup(catalog))
        self.assertFalse(lookup(CapabilityCatalog()))
        self.assertFalse(lookup(catalog, version="1.0.1"))
        self.assertFalse(lookup(catalog, key="weather.core::Other"))
        self.assertFalse(lookup(catalog, operation=ScientificOperation.CAUSAL))


if __name__ == "__main__":
    main()
