"""Regression contracts for the public Apache connector projection."""

import hashlib
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zipfile import ZipFile

import projection
from projection import Entry, component, project, source
from pydantic import BaseModel


class _Catalog(BaseModel, strict=True, extra="forbid"):
    version: str
    components: list[Entry]
    kamelets: list[Entry]


def _kamelet(role: str, version: str = "4.18.3") -> bytes:
    return f"""
kind: Kamelet
metadata:
  name: test-source
  labels:
    camel.apache.org/kamelet.type: {role}
  annotations:
    camel.apache.org/catalog.version: "{version}"
spec:
  definition:
    title: Test
    description: "Poll events. For example, https://private.test"
    required: [topic]
    properties:
      topic:
        type: string
        example: private
      identifier:
        type: string
        x-descriptors: [urn:camel:group:credentials]
      login:
        type: string
        format: password
        default: private
      keyMaterial:
        type: binary
      retries:
        type: long
  template:
    from:
      uri: private
""".encode()


class CatalogTest(unittest.TestCase):
    def test_upstream_discovery_and_sensitive_fields(self) -> None:
        data = Path(__file__).with_name("catalog.json").read_bytes()
        self.assertEqual(
            hashlib.sha256(data).hexdigest(),
            "231ee2081d3f0d2b7cb47b1a28841d3b8f2b827e9a9248642ac93ffd293133bb",
        )
        catalog = _Catalog.model_validate_json(data)
        self.assertEqual(catalog.version, "camel-4.18.5-kamelets-4.18.3-v1")
        self.assertEqual(len(catalog.components), 393)
        self.assertEqual(len(catalog.kamelets), 94)
        for entries, version in (
            (catalog.components, "4.18.5"),
            (catalog.kamelets, "4.18.3"),
        ):
            ids = [entry.id for entry in entries]
            self.assertEqual(ids, sorted(set(ids)))
            for entry in entries:
                self.assertEqual(entry.version, version)
                names = [p.name for p in entry.parameters]
                self.assertEqual(names, sorted(set(names)))
                for text in (entry.title, entry.description):
                    self.assertTrue(text.isprintable())
                    self.assertNotRegex(text, r"[<>{}@=$]|://")
        kafka = next(e for e in catalog.kamelets if e.id == "kafka-source")
        fields = {p.name: p for p in kafka.parameters}
        self.assertTrue(fields["topic"].required)
        self.assertTrue(fields["saslPassword"].secret)

    def test_source_discovery_discards_values_and_code(self) -> None:
        for role in ("action", "sink"):
            self.assertIsNone(source(_kamelet(role)))
        item = source(_kamelet("source"))
        if item is None:
            self.fail("Missing source")
        self.assertNotIn("private", item.model_dump_json())
        fields = {p.name: p for p in item.parameters}
        self.assertEqual(fields["retries"].kind, "integer")
        self.assertTrue(fields["topic"].required)
        self.assertFalse(fields["topic"].secret)
        for name in ("identifier", "login", "keyMaterial"):
            self.assertTrue(fields[name].secret)
        with self.assertRaises(ValueError):
            source(_kamelet("source", "4.19.0"))

    def test_component_flags_and_display_invariants(self) -> None:
        def parse(description: str, version: str = "4.18.5") -> Entry:
            document = {
                "component": {
                    "title": "Stream",
                    "scheme": "test",
                    "description": description,
                    "version": version,
                },
                "properties": {
                    "bucket": {"type": "string", "secret": True},
                    "accessToken": {
                        "type": "string",
                        "defaultValue": "private",
                    },
                },
            }
            return component(json.dumps(document).encode())

        entry = parse("Poll data.")
        self.assertTrue(all(p.secret for p in entry.parameters))
        self.assertNotIn("private", entry.model_dump_json())
        for unsafe in ("", "a" * 193, "<b>", "${env:X}", "http://host", "\x00"):
            with self.subTest(unsafe=unsafe), self.assertRaises(ValueError):
                parse(unsafe)
        with self.assertRaises(ValueError):
            parse("Poll data.", "4.19.0")

    def test_archive_selection_order_and_duplicate_rejection(self) -> None:
        with TemporaryDirectory() as directory:
            archive = Path(directory) / "fixture.jar"

            def fixture() -> _Catalog:
                digest = hashlib.sha256(archive.read_bytes()).hexdigest()
                with patch.multiple(
                    projection, CATALOG_SHA=digest, KAMELETS_SHA=digest
                ):
                    return _Catalog.model_validate_json(
                        project(archive, archive)
                    )

            with ZipFile(archive, "w") as jar:
                jar.writestr("other/skip.json", b"unrelated")
                for name in ("beta", "alpha"):
                    jar.writestr(
                        f"org/apache/camel/catalog/components/{name}.json",
                        json.dumps(
                            {
                                "component": {
                                    "title": name,
                                    "scheme": name,
                                    "description": "Test.",
                                    "version": "4.18.5",
                                },
                                "properties": {},
                            }
                        ),
                    )
                jar.writestr("kamelets/out.kamelet.yaml", _kamelet("sink"))
            with self.assertRaisesRegex(ValueError, "No matching schemas"):
                fixture()
            with ZipFile(archive, "a") as jar:
                jar.writestr("kamelets/in.kamelet.yaml", _kamelet("source"))
            catalog = fixture()
            self.assertEqual(
                [e.id for e in catalog.components], ["alpha", "beta"]
            )
            self.assertEqual([e.id for e in catalog.kamelets], ["test-source"])
            with ZipFile(archive, "a") as jar:
                jar.writestr("kamelets/again.kamelet.yaml", _kamelet("source"))
            with self.assertRaisesRegex(ValueError, "Duplicate"):
                fixture()

    def test_digest_checked_before_parsing(self) -> None:
        with TemporaryDirectory() as directory:
            archive = Path(directory) / "tampered.jar"
            archive.write_bytes(b"not a zip file")
            with self.assertRaisesRegex(ValueError, "digest"):
                project(archive, archive)


if __name__ == "__main__":
    unittest.main()
