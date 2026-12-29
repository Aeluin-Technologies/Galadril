"""Both manual actions must refuse unexpected inputs before dispatch."""

import unittest
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from science.cooperation.staging import check_inputs, read_input, verify_link


class RunfilesTest(unittest.TestCase):
    def test_require_the_named_entry_and_exclude_other_stages(self) -> None:
        for phase in ("link", "fit"):
            other = "link" if phase == "fit" else "fit"
            expected = f"cooperation/blind_{phase}.input"
            clean = (
                "__init__.py",
                "allocation/panel.py",
                "registers/triads.py",
                expected,
            )
            check_inputs(phase, clean)
            for extra in (
                "allocation/generator.py",
                "allocation/grading.py",
                "cooperation/study.py",
                "cooperation/custody.py",
                "cooperation/replication.seed",
                "cooperation/grading.jsonl",
                "cooperation/arbitrary.py",
                "cooperation/../../exposure",
                "registers/truth.py",
                f"cooperation/blind_{other}.input",
                f"cooperation/blind_{other}.py",
                expected,
            ):
                with self.subTest(extra=extra), self.assertRaises(ValueError):
                    check_inputs(phase, (*clean, extra))
            with self.assertRaises(ValueError):
                check_inputs(phase, clean[:-1])
            with self.assertRaises(ValueError):
                check_inputs("unknown", clean)

    def test_verify_each_historical_asset_before_release(self) -> None:
        files = (
            "model.json",
            "flat.json",
            "projected.jsonl",
            "receipts.jsonl",
            "wires.bin",
        )
        with TemporaryDirectory() as folder:
            root = Path(folder)
            pins = {k: sha256(k.encode()).hexdigest() for k in files}
            for k in files:
                (root / k).write_bytes(k.encode())
            verify_link(root, pins)
            for k in files:
                with self.subTest(asset=k):
                    (root / k).write_bytes(b"foreign")
                    with self.assertRaises(ValueError):
                        verify_link(root, pins)
                    (root / k).write_bytes(k.encode())
                    with self.assertRaises(ValueError):
                        verify_link(
                            root,
                            {
                                name: digest
                                for name, digest in pins.items()
                                if name != k
                            },
                        )

    def test_workspace_sentinel_excludes_hidden_grader_dependency(self) -> None:
        with TemporaryDirectory() as folder:
            root = Path(folder)
            folder_path = root / "cooperation"
            folder_path.mkdir()
            path = folder_path / "blind_link.input"
            for data in (
                b"",
                b"synthetic",
                b"galadril/split-register/v1\0fit\0synthetic",
            ):
                path.write_bytes(data)
                with self.assertRaises(ValueError):
                    read_input("link", root)
            path.write_bytes(b"galadril/split-register/v1\0link\0synthetic")
            self.assertEqual(read_input("link", root), b"synthetic")
            link = root / "alias"
            link.symlink_to(folder_path, target_is_directory=True)
            with self.assertRaises(ValueError):
                read_input("link", root)
            link.unlink()
            hidden = root / "allocation"
            hidden.mkdir()
            (hidden / "generator.py").touch()
            with self.assertRaises(ValueError):
                read_input("link", root)


if __name__ == "__main__":
    unittest.main()
