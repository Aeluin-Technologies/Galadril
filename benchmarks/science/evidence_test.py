"""Exercise the actual test runner's private evidence boundary."""

import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from science.evidence import output_directory, publish
from science.files import (
    directory,
    worker_descriptor,
    worker_scratch,
    worker_writer,
)


class WorkerTest(unittest.TestCase):
    """Check scratch ownership independently of a successful model fit."""

    def test_limit_scratch_to_the_current_action(self) -> None:
        with worker_scratch() as scratch:
            current = Path(scratch)
            self.assertEqual(current.parent, Path(os.environ["TEST_TMPDIR"]))
            self.assertEqual(current.stat().st_mode & 0o777, 0o700)
        self.assertFalse(current.exists())
        with TemporaryDirectory() as foreign:
            for candidate in (
                foreign,
                "",
                foreign + "/../" + Path(foreign).name,
            ):
                with (
                    self.subTest(candidate=candidate),
                    patch.dict(os.environ, {"TEST_TMPDIR": candidate}),
                    self.assertRaises(ValueError),
                    worker_scratch(),
                ):
                    self.fail("Foreign directory admitted")

    def test_descriptor_selects_a_directory_across_rename(self) -> None:
        with worker_scratch() as scratch:
            selected = Path(scratch) / "selected"
            selected.mkdir(mode=0o700)
            moved = Path(scratch) / "moved"
            with (
                directory(selected) as fd,
                patch.dict(os.environ, {"GALADRIL_WORKER_FD": str(fd)}),
            ):
                target = worker_descriptor()
                selected.rename(moved)
                selected.mkdir()
                with worker_writer(target, "record") as output:
                    output.write(b"v1")
                with self.assertRaises(FileExistsError):
                    with worker_writer(target, "record"):
                        self.fail("Output overwritten")
                with self.assertRaises(ValueError):
                    with worker_writer(target, "../escape"):
                        self.fail("Parent step accepted")
            self.assertEqual((moved / "record").read_bytes(), b"v1")
            self.assertEqual(list(selected.iterdir()), [])

    def test_reject_ambient_or_nonprivate_descriptors(self) -> None:
        with worker_scratch() as scratch:
            public = Path(scratch) / "public"
            public.mkdir()
            public.chmod(0o755)
            with directory(public) as fd, (public / "file").open("xb") as file:
                for value in ("", "1", "+3", "03", str(fd), str(file.fileno())):
                    with (
                        self.subTest(value=value),
                        patch.dict(os.environ, {"GALADRIL_WORKER_FD": value}),
                        self.assertRaises(ValueError),
                    ):
                        _ = worker_descriptor()


class EvidenceTest(unittest.TestCase):
    def test_scoped_output_is_single_assignment(self) -> None:
        root = output_directory()
        publish("prior.bin", b"first")
        with self.assertRaises(FileExistsError):
            publish("prior.bin", b"replacement")
        self.assertEqual((root / "prior.bin").read_bytes(), b"first")

    def test_reject_other_roots_and_non_leaf_names(self) -> None:
        for name in ("", ".", "..", "a/b", "/absolute", "../sibling", "./a"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                publish(name, b"wrong")
        with TemporaryDirectory() as work:
            with patch.dict(os.environ, {"TEST_UNDECLARED_OUTPUTS_DIR": work}):
                with self.assertRaises(ValueError):
                    publish("prior.bin", b"wrong")
            self.assertEqual(list(Path(work).iterdir()), [])

    def test_refuse_links_even_if_the_destination_is_missing(self) -> None:
        link = output_directory() / "outside.bin"
        with TemporaryDirectory() as work:
            destination = Path(work) / "missing"
            link.symlink_to(destination)
            try:
                with self.assertRaises(FileExistsError):
                    publish(link.name, b"wrong")
                self.assertFalse(destination.exists())
            finally:
                link.unlink()


if __name__ == "__main__":
    unittest.main()
