"""Contract checks for generated public Gateway declarations."""

import re
from unittest import TestCase, main

from galadril_pipeline.config import PipelineConfig
from galadril_pipeline.routing import PipelineRouteTable

from science.models import OperationalWindow, author


class ModelsTest(TestCase):
    def test_scoped_route_and_publication(self) -> None:
        for dataset, owner in (
            ("causrca", "science.machine"),
            ("rivers", "science.river"),
        ):
            bundle = author(
                dataset,
                "tenant_a",
                model="observer",
                artifact_path="/models/v1",
            )
            self.assertEqual(bundle.ontology_id, owner)
            self.assertIn(f'ontology {owner} version "1.0.0"', bundle.source)
            config = PipelineConfig.model_validate_json(bundle.definition)
            table = PipelineRouteTable(config)
            self.assertEqual(table.entry_steps("samples"), ("infer",))
            self.assertEqual(table.route("sink").dependencies, ("resolve",))
            (route,) = config.sources
            assert route.ingestion is not None
            self.assertEqual(route.ingestion.symbol_key, owner + "::Subject")
            key = "tenant_a/raw/science/" + "a" * 32 + "/samples.csv"
            self.assertRegex(key, route.match_pattern)
            for denied in (
                key.replace("tenant_a", "tenant_b"),
                key.replace("science", "other"),
                key.replace("samples", "labels"),
                key.replace("a" * 32, ".."),
            ):
                self.assertIsNone(re.fullmatch(route.match_pattern, denied))

    def test_operational_bucket_is_opt_in(self) -> None:
        for operational, bucket in (
            (None, "15m"),
            (OperationalWindow.QUARTER_HOUR, "1s"),
            (OperationalWindow.HOUR, "1s"),
        ):
            draft = author(
                "rivers",
                "tenant_a",
                model="science_river",
                artifact_path="/models/v1",
                operational=operational,
            )
            self.assertIn(f'"bucket":"{bucket}"', draft.definition)

    def test_invalid_deployment_identifiers(self) -> None:
        for tenant, model, path in (
            ("a|b", "observer", "/models/v1"),
            ("a", "https://example.test", "/models/v1"),
            ("a", "observer", "/models/../keys"),
            ("a", "observer", "/run/secrets"),
        ):
            with self.assertRaises(ValueError):
                author("rivers", tenant, model=model, artifact_path=path)


if __name__ == "__main__":
    main()
