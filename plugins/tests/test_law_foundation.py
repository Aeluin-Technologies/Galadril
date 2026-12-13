"""Exercise the neutral case application without a procedural extension."""

from __future__ import annotations

import os
import unittest
from hashlib import sha256
from importlib.resources import files
from pathlib import Path
from struct import pack

from galadril_plugin_runtime import PluginRegistry
from galadril_plugin_runtime.registry import PluginExecutionError
from galadril_plugin_sdk import MarketplaceDescriptor, PluginManifest
from galadril_plugin_sdk.instances import InstanceBody, InstanceProposal
from pydantic import JsonValue, TypeAdapter

from plugins.proposal_worker import ProposalBinding, ProposalWorker

_CAPABILITY = "law.algorithm.open_case"
_RECORD = TypeAdapter(dict[str, JsonValue])


class LawFoundationTest(unittest.TestCase):
    def setUp(self) -> None:
        self.manifest = PluginManifest.model_validate_json(
            files("galadril_plugins.law").joinpath("plugin.json").read_bytes()
        )
        self.registry = PluginRegistry([self.manifest])
        self.binding = ProposalBinding(
            capability_id=_CAPABILITY,
            capability_version=self.manifest.version,
            publication_sha256="b" * 64,
            artifact_sha256="a" * 64,
        )
        self.worker = ProposalWorker(self.registry, self.binding, "open_case")
        self.worker.load("no-model")

    def _invoke(self, data: dict[str, JsonValue]) -> InstanceProposal:
        result = self.worker.execute(
            "open_case",
            {
                "plugin_binding": _RECORD.validate_json(
                    self.binding.model_dump_json()
                ),
                "parameters": {},
                "data": data,
            },
        )
        proposal = _RECORD.validate_python(result["output"])["proposal"]
        return InstanceProposal.model_validate_json(
            TypeAdapter(JsonValue).dump_json(proposal)
        )

    def test_only_the_reviewable_case_fields_survive(self) -> None:
        for title in ("P-01 • ארכיון", "仲裁事件", "Case ١"):
            with self.subTest(title=title):
                proposal = self._invoke({"title": f"  {title}  "})
                self.assertEqual(
                    proposal,
                    InstanceProposal(
                        symbol="Case",
                        body=InstanceBody(fields={"title": title}),
                    ),
                )
                self.assertEqual(proposal, self._invoke(proposal.body.fields))
        item = self._invoke({"title": "P-02", "reference": "  JR/2026  "})
        self.assertEqual(
            item.body.fields, {"title": "P-02", "reference": "JR/2026"}
        )

    def test_authority_and_procedural_assumptions_are_rejected(self) -> None:
        with self.assertRaises(ValueError):
            self.worker.load("classifier")
        invalid: tuple[dict[str, JsonValue], ...] = (
            {"title": "   "},
            {"title": "P\nQ"},
            {"title": "x" * 257},
            {"title": 42},
            {"reference": "   "},
            {"reference": "x" * 129},
            {"tenant": "foreign"},
            {"instance_id": "target"},
            {"approved": True},
            {"roles": {}},
            {"documents": ["a" * 32]},
            {"jurisdiction": "default"},
            {"claimant": "P-01"},
        )
        for patch in invalid:
            with (
                self.subTest(field=next(iter(patch))),
                self.assertRaises(PluginExecutionError),
            ):
                self._invoke({"title": "P-01", **patch})

    def test_approval_and_studio_refer_to_the_same_independent_foundation(
        self,
    ) -> None:
        root = Path(os.environ["TEST_SRCDIR"]) / os.environ["TEST_WORKSPACE"]
        catalog = TypeAdapter(
            dict[str, list[dict[str, JsonValue]]]
        ).validate_json((root / "plugins/tests/law-approval.json").read_bytes())
        (release,) = catalog["capabilities"]
        self.assertEqual(release["capability_id"], _CAPABILITY)
        self.assertEqual(release["capability_version"], self.manifest.version)
        self.assertEqual(
            release["capability_binding"],
            {
                "artifact_sha256": self.binding.artifact_sha256,
                "projection_version": 1,
                "input_path": "data",
                "output_key": "case_proposal",
            },
        )
        path = "ontologies/socle.gol"
        content = files("galadril_plugins.law").joinpath(path).read_bytes()
        encoded = path.encode()
        digest = sha256(
            pack("<Q", len(encoded))
            + encoded
            + pack("<Q", len(content))
            + content
        )
        self.assertEqual(
            release["ontology_binding"],
            {
                "ontology_id": "law.socle",
                "origin": {
                    "package_version": "0.7.0",
                    "plugin_id": "law",
                    "plugin_version": "0.4.0",
                },
                "source_sha256": digest.hexdigest(),
            },
        )
        descriptor = self.manifest.frontend[_CAPABILITY]
        self.assertEqual(
            release["frontend"],
            _RECORD.validate_json(
                descriptor.model_dump_json(
                    by_alias=True, exclude_defaults=True, exclude_none=True
                )
            ),
        )
        listing = MarketplaceDescriptor.model_validate(release["marketplace"])
        self.assertEqual(listing.name, "Law")
        self.assertFalse(self.manifest.requires)
        context = descriptor.business_context
        self.assertIsNotNone(context)
        if context is None:
            self.fail("Missing case workspace")
        self.assertEqual(context.ontology_id, "law.socle")
        self.assertTrue(
            {
                "Case",
                "Proceeding",
                "LegalOrder",
                "AuthorityCitation",
                "ContestedAct",
            }
            <= set(context.roots)
        )
        self.assertTrue(
            {
                "CaseProceedings",
                "ProceedingContestedActs",
                "Appearance",
                "GoverningLaw",
                "AuthorityTreatment",
            }
            <= set(context.relations)
        )
        self.assertTrue(context.documents)
        self.assertEqual(context.disclosable_fields, {})
        self.assertFalse(context.vault)
        packages = [item["id"] for item in self.registry.ontology_packages()]
        self.assertIn(context.ontology_id, packages)
        self.assertNotIn("law.correspondence", packages)


if __name__ == "__main__":
    unittest.main()
