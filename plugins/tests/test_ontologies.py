"""Plugin sources carry contracts without implementing a second GOL compiler."""

import unittest

from galadril_plugin_runtime import PluginRegistry
from galadril_plugin_sdk.ontologies import (
    GolPackageManifest,
    GolSource,
    OntologyPackage,
)
from pydantic import ValidationError

from plugins.tests.json_assertions import json_at


class Packages(unittest.TestCase):
    def test_catalog_ships_sources_instead_of_a_second_ontology_model(
        self,
    ) -> None:
        packages = PluginRegistry.discover().ontology_packages()
        self.assertEqual(len(packages), 10)
        for package in packages:
            with self.subTest(package=package["id"]):
                self.assertNotIn("ontologies", package)
                self.assertNotIn("imports", package)
                publication = OntologyPackage.model_validate(
                    {
                        key: value
                        for key, value in package.items()
                        if key not in {"plugin_id", "plugin_version"}
                    }
                )
                for source in publication.files:
                    self.assertTrue(source.path.endswith(".gol"))
                    self.assertIn("ontology ", source.text)
                    if publication.id != "law.contentieux":
                        self.assertIn('resource: "gol_resource";', source.text)

    def test_mail_contracts_and_mapping_metadata_remain_explicit(self) -> None:
        mail = next(
            package
            for package in PluginRegistry.discover().ontology_packages()
            if package["id"] == "communication.mail"
        )
        self.assertEqual(
            mail["contracts"],
            {
                "utils.input.email": {
                    "mode": "optional",
                    "targets": ["communication.mail::Message"],
                }
            },
        )
        bindings = mail["bindings"]
        assert isinstance(bindings, dict)
        self.assertIn("communication.mail::MessageBcc", bindings)
        self.assertEqual(
            json_at(bindings, "communication.mail::MessageBcc", "visibility"),
            "mailbox_owner",
        )
        self.assertIn(
            'import type gal.time::Instant version "1.0.0";',
            json_at(mail["files"], 0, "text", expected=str),
        )

    def test_law_contracts_preserve_restricted_fields_and_dependency_imports(
        self,
    ) -> None:
        packages = PluginRegistry.discover().ontology_packages()
        socle = next(item for item in packages if item["id"] == "law.socle")
        self.assertIn(
            "classification: Restricted;",
            json_at(socle["files"], 0, "text", expected=str),
        )
        self.assertIn(
            "compartments: [Legal];",
            json_at(socle["files"], 0, "text", expected=str),
        )
        admin = next(
            item for item in packages if item["id"] == "law.administratif"
        )
        self.assertIn(
            "@label(LegalData)",
            json_at(admin["files"], 0, "text", expected=str),
        )
        self.assertIn(
            'import law.contentieux version "0.5.0" as LawContentieux;',
            json_at(admin["files"], 0, "text", expected=str),
        )
        self.assertNotIn(
            "extends", json_at(admin["files"], 0, "text", expected=str)
        )

    def test_catalog_is_deterministic(self) -> None:
        registry = PluginRegistry.discover()
        self.assertEqual(
            registry.ontology_packages(), registry.ontology_packages()
        )

    def test_source_paths_cannot_escape_packaged_data(self) -> None:
        for path in (
            "../secret.gol",
            "/tmp/a.gol",
            "folder//a.gol",
            "old.json",
            "a\\b.gol",
        ):
            with self.subTest(path=path), self.assertRaises(ValidationError):
                GolSource(path=path, text="ontology demo version 1 {}")

    def test_publication_bounds_the_combined_utf8_source_size(self) -> None:
        source = "é" * (128 * 1024)
        sources = (
            GolSource(path="first.gol", text=source),
            GolSource(path="second.gol", text=source),
        )
        publication = OntologyPackage(
            id="sample.core", name="Sample", version="1", files=sources
        )
        self.assertEqual(publication.files, sources)

        with self.assertRaisesRegex(
            ValidationError, "Ontology package exceeds limit"
        ):
            OntologyPackage(
                id="sample.core",
                name="Sample",
                version="1",
                files=(*sources, GolSource(path="third.gol", text="x")),
            )

    def test_legacy_semantic_packages_are_rejected(self) -> None:
        with self.assertRaises(ValidationError):
            OntologyPackage.model_validate(
                {
                    "id": "sample.core",
                    "name": "sample",
                    "version": "1",
                    "ontologies": [],
                }
            )
        with self.assertRaises(ValidationError):
            GolPackageManifest(
                id="sample.core",
                name="sample",
                version="1",
                files=("a.gol", "a.gol"),
            )


if __name__ == "__main__":
    unittest.main()
