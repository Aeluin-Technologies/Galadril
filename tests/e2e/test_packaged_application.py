"""Install selected wheel resources in an isolated Scribe fixture volume."""

import io
import os
import tarfile
import unittest
from unittest.mock import patch

from environment import configuration_archive
from galadril_plugin_runtime import PluginRegistry
from galadril_plugin_sdk import PluginManifest


class ApplicationVolume(unittest.TestCase):
    def test_only_requested_wheel_is_staged(self) -> None:
        content = configuration_archive(
            streaming=False, scribe_plugins=("law",)
        )
        with tarfile.open(fileobj=io.BytesIO(content)) as archive:
            names = [
                name
                for name in archive.getnames()
                if name.startswith("scribe-plugins/")
            ]
            self.assertIn("scribe-plugins/law/ontologies/core.gol", names)
            self.assertIn("scribe-plugins/law/pipelines/cases.py", names)
            self.assertTrue(
                all(name.startswith("scribe-plugins/law/") for name in names)
            )
            self.assertFalse(any("__pycache__" in name for name in names))
            for name in names:
                self.assertTrue(archive.getmember(name).isfile())
            manifest = archive.extractfile("scribe-plugins/law/plugin.json")
            if manifest is None:
                self.fail("Packaged manifest missing")
            with manifest:
                self.assertEqual(
                    PluginManifest.model_validate_json(manifest.read()).id,
                    "law",
                )

    def test_legal_distributions_resolve_the_same_foundation(self) -> None:
        """Check release and ontology pins in the unpacked application inventory."""
        distributions = (
            "law",
            "contentieux_administratif",
            "contentieux_judiciaire",
        )
        content = configuration_archive(
            streaming=False, scribe_plugins=distributions
        )
        packages: dict[str, PluginManifest] = {}
        with tarfile.open(fileobj=io.BytesIO(content)) as archive:
            for name in distributions:
                root = f"scribe-plugins/{name}"
                manifest = archive.extractfile(f"{root}/plugin.json")
                if manifest is None:
                    self.fail(f"Missing packaged manifest for {name}")
                with manifest:
                    parsed = PluginManifest.model_validate_json(manifest.read())
                self.assertEqual((parsed.id, parsed.version), (name, "0.5.0"))
                for item in parsed.ontologies:
                    version = (
                        "1.4.0" if item.id == "law.correspondence" else "0.10.0"
                    )
                    self.assertEqual(item.version, version)
                    for path in item.files:
                        self.assertTrue(
                            archive.getmember(f"{root}/{path}").isfile()
                        )
                packages[name] = parsed
        law = packages["law"]
        self.assertEqual(
            {item.id for item in law.ontologies},
            {
                "law.core",
                "law.filings",
                "law.arguments",
                "law.evidence",
                "law.litigation",
                "law.correspondence",
            },
        )
        for name in distributions[1:]:
            self.assertEqual(packages[name].requires["law"], law.version)
        specialist = packages["contentieux_administratif"]
        pin = specialist.ontology_dependencies["law.core"]
        self.assertEqual((pin.plugin_id, pin.version), (law.id, "0.10.0"))
        self.assertEqual(
            [item.id for item in specialist.ontologies], ["law.administratif"]
        )
        self.assertEqual(
            {item.id for item in packages["contentieux_judiciaire"].ontologies},
            {"law.judiciaire", "law.penal"},
        )

    def test_host_can_load_the_specialists_used_by_pengolo(self) -> None:
        """Exercise deployed discovery before relying on these IDs in live tests."""
        specialist = "contentieux_administratif"
        with patch.dict(os.environ, GALADRIL_PLUGIN_ALLOWLIST=specialist):
            self.assertFalse(PluginRegistry.discover().ontology_packages())
        with patch.dict(
            os.environ, GALADRIL_PLUGIN_ALLOWLIST="law," + specialist
        ):
            registry = PluginRegistry.discover()
            skills = {item.capability.id for item in registry.skills()}
            packages = registry.ontology_packages()
            self.assertFalse(registry.unavailable)
        for role in (
            "faits",
            "jurisprudence",
            "normes",
            "objections",
            "procedure",
            "redaction",
            "relecture",
        ):
            self.assertIn(f"{specialist}.skill.{role}", skills)
        self.assertIn("law.administratif", [item["id"] for item in packages])
        self.assertNotIn(
            "law.correspondence", [item["id"] for item in packages]
        )

    def test_unknown_ambiguous_and_unsafe_selections_fail(self) -> None:
        for selection in (("not_installed",), ("../law",), ("law", "law")):
            with (
                self.subTest(selection=selection),
                self.assertRaises(ValueError),
            ):
                configuration_archive(streaming=False, scribe_plugins=selection)


if __name__ == "__main__":
    unittest.main()
