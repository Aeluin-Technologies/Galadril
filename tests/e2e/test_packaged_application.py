"""Install selected wheel resources in an isolated Scribe fixture volume."""

import io
import tarfile
import unittest

from environment import configuration_archive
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
            self.assertIn("scribe-plugins/law/ontologies/socle.gol", names)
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

    def test_unknown_ambiguous_and_unsafe_selections_fail(self) -> None:
        for selection in (("not_installed",), ("../law",), ("law", "law")):
            with (
                self.subTest(selection=selection),
                self.assertRaises(ValueError),
            ):
                configuration_archive(streaming=False, scribe_plugins=selection)


if __name__ == "__main__":
    unittest.main()
