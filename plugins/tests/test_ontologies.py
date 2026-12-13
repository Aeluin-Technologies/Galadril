"""Plugin sources carry contracts without implementing a second GOL compiler."""

import unittest
from importlib.resources import files

from galadril_plugin_runtime import PluginRegistry
from galadril_plugin_sdk import MarketplaceDescriptor, PluginManifest
from galadril_plugin_sdk.instances import Assertion, DefinitionPin, InstanceBody
from galadril_plugin_sdk.ontologies import (
    GolPackageManifest,
    GolSource,
    OntologyPackage,
)
from galadril_plugins.recours_contentieux_administratif.migrations.legacy_codes import (
    translate_codes,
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
                },
                "utils.algorithm.message_observation": {
                    "mode": "required",
                    "targets": ["communication.mail::Message"],
                },
                "utils.algorithm.attachment_observation": {
                    "mode": "required",
                    "targets": ["communication.mail::Attachment"],
                },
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
        self.assertEqual(socle["plugin_id"], "law")
        self.assertEqual(socle["version"], "0.7.0")
        source = json_at(socle["files"], 0, "text", expected=str)
        self.assertIn(
            "enum PartyKind { natural_person, legal_person, other }", source
        )
        self.assertIn(
            "field party_kind: Option<PartyKind> @label(LegalData);", source
        )
        self.assertIn("access PartyKind {", source)
        self.assertEqual(
            admin["plugin_id"], "recours_contentieux_administratif"
        )
        self.assertEqual(
            {
                json_at(item, "id", expected=str)
                for item in packages
                if item["plugin_id"] == "contentieux_judiciaire"
            },
            {"law.judiciaire", "law.penal"},
        )
        self.assertEqual(admin["version"], "0.6.0")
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

    def test_base_legal_order_is_available_without_specialist_plugins(
        self,
    ) -> None:
        package = files("galadril_plugins.law")
        manifest = PluginManifest.model_validate_json(
            package.joinpath("plugin.json").read_bytes()
        )
        registry = PluginRegistry([manifest])
        self.assertEqual(
            {
                json_at(item, "id", expected=str)
                for item in registry.ontology_packages()
            },
            {
                "law.socle",
                "law.ecritures",
                "law.moyens",
                "law.preuves",
                "law.contentieux",
            },
        )
        self.assertFalse(manifest.document_templates)
        context = manifest.frontend["law.algorithm.open_case"].business_context
        assert context is not None
        self.assertTrue(
            {"LegalOrder", "AuthorityCitation"} <= set(context.roots)
        )
        self.assertTrue(
            {"GoverningLaw", "AuthorityTreatment"} <= set(context.relations)
        )

    def test_litigation_workspace_uses_the_reviewed_proposal_contract(
        self,
    ) -> None:
        package = files("galadril_plugins.recours_contentieux_administratif")
        manifest = PluginManifest.model_validate_json(
            package.joinpath("plugin.json").read_bytes()
        )
        capability = (
            "recours_contentieux_administratif.algorithm.propose_evidence"
        )
        descriptor = manifest.frontend[capability]
        context = descriptor.business_context
        assert context is not None
        self.assertEqual(context.ontology_id, "law.socle")
        self.assertTrue(context.documents)
        self.assertTrue(
            {"Case", "Proceeding", "Exhibit", "EvidenceCandidate"}
            <= set(context.roots)
        )
        self.assertTrue(
            {"Appearance", "CaseProceedings", "CaseExhibits", "CaseEvidence"}
            <= set(context.relations)
        )
        symbols = {name.lower() for name in context.roots + context.relations}
        for entry in descriptor.entries:
            self.assertIn(entry.id, symbols)
        for slot in context.vault:
            self.assertIn("document_inject", slot.purposes)
            self.assertNotIn("model", slot.purposes)
        marketplace = MarketplaceDescriptor.model_validate_json(
            package.joinpath("marketplace.json").read_bytes()
        )
        self.assertTrue(marketplace.permissions)
        self.assertTrue(marketplace.requirements)

    def test_unattributed_candidate_is_rejected_at_worker_boundary(
        self,
    ) -> None:
        proposal = PluginRegistry.discover().proposal_contract(
            "recours_contentieux_administratif.algorithm.propose_evidence",
            "0.4.0",
        )
        with self.assertRaises(ValueError):
            proposal.validate_output(
                {
                    "symbol": "EvidenceCandidate",
                    "body": {"fields": {"passage": "Unverified"}},
                }
            )

    def test_legacy_translation_preserves_the_original_and_its_evidence(
        self,
    ) -> None:
        source = DefinitionPin(
            ontology_id="law.ecritures",
            module_version="0.5.0",
            symbol="Filing",
            kind="entity",
            source_revision="original",
            generation="a" * 32,
            sha256="b" * 64,
        )
        original = InstanceBody(
            fields={"kind": "courrier", "title": "Original"},
            documents=("a" * 32,),
            assertions=(Assertion(field="title", document="a" * 32),),
        )
        replacement = translate_codes(source, original)
        self.assertEqual(original.fields["kind"], "courrier")
        self.assertEqual(replacement.fields["kind"], "correspondence")
        self.assertEqual(replacement.fields["title"], "Original")
        self.assertEqual(replacement.assertions, original.assertions)
        self.assertEqual(replacement.documents, original.documents)
        with self.assertRaises(ValueError):
            translate_codes(source, replacement)
        with self.assertRaises(ValueError):
            translate_codes(
                source.model_copy(update={"module_version": "0.6.0"}),
                original,
            )
        with self.assertRaises(ValueError):
            translate_codes(
                source.model_copy(
                    update={"symbol": "Party", "ontology_id": "law.socle"}
                ),
                InstanceBody(fields={"representation": "avocat"}),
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
