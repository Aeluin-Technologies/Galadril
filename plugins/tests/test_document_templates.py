"""Packaged template discovery never imports executable plugin bindings."""

import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import galadril_plugins.recours_contentieux_administratif
from galadril_plugin_runtime import PluginRegistry
from pydantic import JsonValue, TypeAdapter

from plugins.tests.json_assertions import json_at

_JSON_OBJECT = TypeAdapter(dict[str, JsonValue])
_COORDINATES = TypeAdapter(list[float])


class PackagedTemplatesTest(unittest.TestCase):
    @unittest.skipUnless(
        shutil.which("tectonic") and shutil.which("pdftotext"),
        "Requires Tectonic and pdftotext",
    )
    def test_piece_citations_accept_page_details_in_quote_attributions(
        self,
    ) -> None:
        source = (
            Path(
                galadril_plugins.recours_contentieux_administratif.__file__
            ).parent
            / "latex"
        )
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            shutil.copyfile(
                source / "recoursadmin.cls", root / "recoursadmin.cls"
            )
            (root / "citation.tex").write_text(
                r"""
\documentclass{recoursadmin}
\begin{document}
\DeclarerPiece{17}{Lettre du maire}
\begin{citationjuridique}[\CitationPiece[p.~4]{17}]
Extrait de la lettre.
\end{citationjuridique}
\begin{quote}[\pieceint[pp.~5--6]{\DernierePiece}]
Autre extrait.
\end{quote}
\CitationPiece{17}
\CitationPiece[p.~7]{17}
\end{document}
""",
                encoding="utf-8",
            )
            result = subprocess.run(
                ["tectonic", "--only-cached", "--untrusted", "citation.tex"],
                cwd=root,
                capture_output=True,
                text=True,
                timeout=60,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            pdf_text = subprocess.check_output(
                ["pdftotext", "-layout", root / "citation.pdf", "-"],
                text=True,
                timeout=30,
            )
            for suffix in (" (p. 4)", " (pp. 5–6)", "", " (p. 7)"):
                self.assertRegex(
                    pdf_text,
                    r"(?m)^\s*Pièce\s+n[ᵒº°o]\s*17\s*:\s*Lettre du maire"
                    + re.escape(suffix)
                    + r"[ \t]*$",
                )

    @unittest.skipUnless(
        shutil.which("tectonic") and shutil.which("qpdf"),
        "Requires Tectonic and qpdf",
    )
    def test_packaged_filings_compile_with_a_native_signature_field(
        self,
    ) -> None:
        sources = (
            Path(
                galadril_plugins.recours_contentieux_administratif.__file__
            ).parent
            / "latex"
        )
        for draft, field in (
            ("courrier", "galadril:sender"),
            ("memoire", "galadril:claimant"),
            ("requete", "galadril:claimant"),
        ):
            with (
                self.subTest(draft=draft),
                tempfile.TemporaryDirectory() as directory,
            ):
                root = Path(directory)
                shutil.copytree(sources, root, dirs_exist_ok=True)
                (root / "information.tex").write_text("", encoding="utf-8")
                (root / "draft.tex").write_text(
                    rf"\input{{{draft}}}", encoding="utf-8"
                )
                subprocess.run(
                    ["tectonic", "--only-cached", "--untrusted", "main.tex"],
                    cwd=root,
                    capture_output=True,
                    check=True,
                    timeout=60,
                )
                pdf = _JSON_OBJECT.validate_json(
                    subprocess.check_output(
                        [
                            "qpdf",
                            "--json",
                            "--json-key=acroform",
                            "--json-key=qpdf",
                            root / "main.pdf",
                        ],
                        timeout=30,
                    )
                )
                fields = json_at(pdf, "acroform", "fields")
                assert isinstance(fields, list)
                self.assertEqual(
                    [
                        (
                            json_at(item, "fullname"),
                            json_at(item, "fieldtype"),
                            json_at(item, "value"),
                        )
                        for item in fields
                    ],
                    [(field, "/Sig", None)],
                )
                pages = int(
                    subprocess.check_output(
                        ["qpdf", "--show-npages", root / "main.pdf"], timeout=30
                    )
                )
                self.assertEqual(
                    json_at(fields[0], "pageposfrom1"),
                    pages if draft == "courrier" else pages - 1,
                )
                annotation = json_at(
                    fields[0], "annotation", "object", expected=str
                )
                rectangle = json_at(
                    pdf, "qpdf", 1, "obj:" + annotation, "value", "/Rect"
                )
                left, bottom, right, top = _COORDINATES.validate_python(
                    rectangle, strict=True
                )
                self.assertAlmostEqual(right - left, 136, places=2)
                self.assertAlmostEqual(top - bottom, 64, places=2)

    def test_pengolo_receives_the_legal_method_and_reference_material(
        self,
    ) -> None:
        skills = {
            skill.capability.id: skill.instructions
            for skill in PluginRegistry.discover().skills()
        }
        case_law = skills[
            "recours_contentieux_administratif.skill.jurisprudence"
        ]
        self.assertIn("case_chronology", case_law)
        self.assertIn("FR.TA.JUGE_REFERES", case_law)
        norms = skills["recours_contentieux_administratif.skill.veille"]
        self.assertIn("valid_from", norms)
        self.assertIn("The renumbering blind spot", norms)
        self.assertIn("UNTS", norms)
        writing = skills["recours_contentieux_administratif.skill.redaction"]
        for marker in (
            "nature, date et objet",
            "sans avocat",
            "identifiants de travail",
            r"\ModeREP",
            "légalité externe",
            "avant dire droit",
            "R. 611-8-1",
            "R. 411-1",
            r"\AjouterPartie",
            r"\DeclarerNorme",
            r"\SignatureActe",
            "plein contentieux",
        ):
            with self.subTest(marker=marker):
                self.assertIn(marker, writing)
        coordination = skills[
            "recours_contentieux_administratif.skill.coordination"
        ]
        self.assertIn("current_facts", coordination)
        self.assertIn("reviewer_evidence", coordination)
        for marker in (
            "mono-agent",
            "document_search",
            "search_official_law",
            "consult_official_law",
            "si disponible",
        ):
            with self.subTest(marker=marker):
                self.assertIn(marker, coordination)

    def test_saved_administrative_project_resolves_to_new_context(self) -> None:
        """Opening a saved project still uses the scoped specialist context."""
        catalog = PluginRegistry.discover().catalog
        context = catalog.resolve_execution_context("law.administratif")
        self.assertEqual(
            context.id, "recours_contentieux_administratif.administratif"
        )
        self.assertEqual(
            context, catalog.resolve_execution_context("administratif")
        )
        self.assertEqual(context.privacy, "pseudonymized")
        self.assertTrue(
            catalog.execution_allowed(
                "recours_contentieux_administratif.skill.redaction", context.id
            )
        )
        self.assertFalse(
            catalog.execution_allowed(
                "contentieux_judiciaire.skill.penal", context.id
            )
        )

    def test_law_template_and_specialists_are_discoverable(self) -> None:
        registry = PluginRegistry.discover()
        workers = [
            skill
            for skill in registry.skills()
            if skill.capability.plugin_id == "recours_contentieux_administratif"
            and skill.capability.execution_profile.role == "specialist"
        ]
        self.assertEqual(len(workers), 8)
        templates = [
            entry
            for entry in registry.document_templates()
            if entry["plugin_id"] == "recours_contentieux_administratif"
        ]
        self.assertCountEqual(
            [entry["key"] for entry in templates],
            ["recoursadmin.json", "dossier.json", "pleadings.json"],
        )
        letter = next(
            entry["template"]
            for entry in templates
            if entry["key"] == "dossier.json"
        )
        assert isinstance(letter, dict)
        variables = letter["variables"]
        assert isinstance(variables, dict)
        self.assertEqual(
            set(variables),
            {
                "vault_party_name",
                "vault_party_address",
                "court",
                "registry_address",
                "number",
                "subject",
                "body",
                "document_date",
            },
        )
        bundled = letter["assets"]
        assert isinstance(bundled, list)
        source = (
            Path(
                galadril_plugins.recours_contentieux_administratif.__file__
            ).parent
            / "latex"
            / "dossier"
        )
        for asset in bundled:
            assert isinstance(asset, dict)
            path = asset["path"]
            assert isinstance(path, str)
            self.assertEqual(
                asset["data"], list(source.joinpath(path).read_bytes())
            )

        filing = next(
            entry for entry in templates if entry["key"] == "recoursadmin.json"
        )
        self.assertEqual(
            filing["execution_context"],
            "recours_contentieux_administratif.administratif",
        )
        template = filing["template"]
        self.assertIsInstance(template, dict)
        assert isinstance(template, dict)
        self.assertEqual(template["scope"], "plugin")
        self.assertEqual(
            template["plugin"], "recours_contentieux_administratif"
        )
        self.assertEqual(template["entrypoint"], "main.tex")
        assets = template["assets"]
        assert isinstance(assets, list)
        sources = (
            Path(
                galadril_plugins.recours_contentieux_administratif.__file__
            ).parent
            / "latex"
        )
        paths: set[str] = set()
        for asset in assets:
            assert isinstance(asset, dict)
            path, data = asset["path"], asset["data"]
            assert isinstance(path, str) and isinstance(data, list)
            paths.add(path)
            self.assertEqual(data, list(sources.joinpath(path).read_bytes()))
        self.assertEqual(
            paths,
            {
                "recoursadmin.cls",
                "main.tex",
                "information.tex",
                "draft.tex",
                "requete.tex",
                "memoire.tex",
                "courrier.tex",
            },
        )
        skills = {
            skill.capability.id: skill.instructions
            for skill in registry.skills()
            if skill.capability.plugin_id == "recours_contentieux_administratif"
        }
        self.assertEqual(
            set(skills),
            {
                "recours_contentieux_administratif.skill.coordination",
                "recours_contentieux_administratif.skill.raisonnement",
                "recours_contentieux_administratif.skill.faits",
                "recours_contentieux_administratif.skill.recevabilite",
                "recours_contentieux_administratif.skill.jurisprudence",
                "recours_contentieux_administratif.skill.veille",
                "recours_contentieux_administratif.skill.partie-adverse",
                "recours_contentieux_administratif.skill.redaction",
                "recours_contentieux_administratif.skill.citations",
                "recours_contentieux_administratif.skill.relecture",
            },
        )
        prompt = skills["recours_contentieux_administratif.skill.raisonnement"]
        examples = prompt.split("\n### ")[1:]
        self.assertEqual(len(examples), 3)
        self.assertNotIn(
            "### Jean Lessi",
            skills["recours_contentieux_administratif.skill.redaction"],
        )
        for example in examples:
            self.assertEqual(
                sum(line.startswith("> «") for line in example.splitlines()), 1
            )
            self.assertIn(
                "https://www.conseil-etat.fr/fr/arianeweb/CRP/conclusion/",
                example,
            )
        self.assertFalse(
            any(
                plugin == "recours_contentieux_administratif"
                for plugin, _ in registry.services()
            )
        )

    def test_pleadings_package_binds_the_reviewed_class_and_sources(
        self,
    ) -> None:
        entry = next(
            item
            for item in PluginRegistry.discover().document_templates()
            if item["plugin_id"] == "recours_contentieux_administratif"
            and item["key"] == "pleadings.json"
        )
        template = entry["template"]
        assert isinstance(template, dict)
        self.assertEqual(
            template["plugin"], "recours_contentieux_administratif"
        )
        self.assertEqual(template["scope"], "plugin")
        self.assertEqual(template["entrypoint"], "main.tex")
        assets = template["assets"]
        assert isinstance(assets, list)
        source = (
            Path(
                galadril_plugins.recours_contentieux_administratif.__file__
            ).parent
            / "latex"
        )
        expected = {
            "recoursadmin.cls": source / "recoursadmin.cls",
            "main.tex": source / "pleadings/main.tex",
            "draft.tex": source / "pleadings/draft.tex",
            "pieces.tex": source / "pleadings/pieces.tex",
        }
        for asset in assets:
            assert isinstance(asset, dict)
            path = asset["path"]
            assert isinstance(path, str)
            self.assertEqual(
                asset["data"], list(expected.pop(path).read_bytes())
            )
        self.assertFalse(expected)

    def test_law_date_is_an_explicit_required_case_binding(self) -> None:
        templates = PluginRegistry.discover().document_templates()
        entry = next(
            item
            for item in templates
            if item["plugin_id"] == "recours_contentieux_administratif"
            and item["key"] == "recoursadmin.json"
        )
        template = entry["template"]
        assert isinstance(template, dict)
        variables = template["variables"]
        assert isinstance(variables, dict)
        self.assertEqual(
            variables.get("project_document_date"),
            {"kind": "text", "required": True, "choices": []},
        )
        assets = template["assets"]
        assert isinstance(assets, list)
        information = next(
            item
            for item in assets
            if isinstance(item, dict) and item["path"] == "information.tex"
        )
        data = information["data"]
        assert isinstance(data, list)
        self.assertTrue(
            all(isinstance(value, int) and 0 <= value <= 255 for value in data)
        )
        self.assertIn(
            rb"\DateDepot{<<galadril:project_document_date>>}",
            bytes(value for value in data if isinstance(value, int)),
        )

    @unittest.skipUnless(
        shutil.which("tectonic") and shutil.which("qpdf"),
        "Requires Tectonic and qpdf",
    )
    def test_signature_fields_are_optional_named_and_empty(self) -> None:
        sources = (
            Path(
                galadril_plugins.recours_contentieux_administratif.__file__
            ).parent
            / "latex"
        )
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            shutil.copy2(sources / "recoursadmin.cls", root)
            for enabled in (False, True):
                setup = r"\GaladrilEnableSignatureFields" if enabled else ""
                (root / "signature.tex").write_text(
                    r"\documentclass{recoursadmin}"
                    + "\n"
                    + setup
                    + "\n"
                    + r"\begin{document}\SignatureRequerant\newpage"
                    + (
                        r"\GaladrilSignatureSlot{counsel}{136bp}{34bp}"
                        if enabled
                        else "{}Suite"
                    )
                    + r"\end{document}",
                    encoding="utf-8",
                )
                compilation = subprocess.run(
                    [
                        "tectonic",
                        "--only-cached",
                        "--untrusted",
                        "signature.tex",
                    ],
                    cwd=root,
                    capture_output=True,
                    check=False,
                    timeout=60,
                )
                self.assertEqual(
                    compilation.returncode,
                    0,
                    compilation.stderr.decode(errors="replace"),
                )
                pdf = subprocess.check_output(
                    [
                        "qpdf",
                        "--json",
                        "--json-key=acroform",
                        root / "signature.pdf",
                    ],
                    timeout=30,
                )
                fields = json_at(
                    _JSON_OBJECT.validate_json(pdf), "acroform", "fields"
                )
                assert isinstance(fields, list)
                self.assertEqual(
                    [
                        (
                            json_at(f, "fullname"),
                            json_at(f, "fieldtype"),
                            json_at(f, "pageposfrom1"),
                            json_at(f, "value"),
                        )
                        for f in fields
                    ],
                    [
                        ("galadril:claimant", "/Sig", 1, None),
                        ("galadril:counsel", "/Sig", 2, None),
                    ]
                    if enabled
                    else [],
                )

    def test_packaged_classes_are_discovered_with_trusted_provenance(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            package = Path(directory) / "galadril_plugins"
            shutil.copytree(
                Path(__file__).parent / "fixtures/fixture", package / "fixture"
            )
            result = subprocess.run(
                [
                    sys.executable,
                    "-c",
                    """
import sys
from galadril_plugin_runtime import PluginRegistry
inventory = [
    entry for entry in PluginRegistry.discover().document_templates()
    if entry['plugin_id'] == 'fixture'
]
assert len(inventory) == 1
entry = inventory[0]
assert entry['plugin_id'] == 'fixture'
assert entry['plugin_version'] == '1.0.0'
assert entry['template']['scope'] == 'plugin'
assert entry['template']['plugin'] == 'fixture'
assert 'owner' not in entry['template']
assert any(asset['path'] == 'letter.cls' for asset in entry['template']['assets'])
assert 'galadril_plugins.fixture.handlers' not in sys.modules
assert 'galadril_plugins.fixture.scribe' not in sys.modules
""",
                ],
                env={
                    **os.environ,
                    "PYTHONPATH": os.pathsep.join((directory, *sys.path)),
                },
                cwd=directory,
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            self.assertEqual(
                result.returncode, 0, result.stdout + result.stderr
            )


if __name__ == "__main__":
    unittest.main()
