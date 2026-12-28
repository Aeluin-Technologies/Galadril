"""Read the actual five-node provider outputs through a controlled GOL peer."""

import os
import subprocess
import unittest
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory
from typing import override

from science.amarth_inference import finite_test


_FILES = (
    ("finite-input.bin", 131072),
    ("finite-exact.tsv", 366736),
    ("finite-observed.tsv", 524547),
)


def _field(directory: Path, name: str, size: int) -> bytes:
    with (directory / name).open("rb") as stream:
        raw = stream.read(size + 1)
    if len(raw) != size:
        raise ValueError("unexpected finite artifact size")
    return raw


def _review(directory: Path) -> tuple[int, bytes]:
    """Send the three fixed-size fields to the independently pinned peer."""
    result = subprocess.run(
        ["platform/amarth/tests/review_finite"],
        input=b"".join(_field(directory, name, size) for name, size in _FILES),
        capture_output=True,
        check=False,
        timeout=30,
    )
    return result.returncode, result.stdout


class FiniteReceiptTest(finite_test.FiniteTest):
    """Reuse the standalone numerical checks before reading any receipt."""

    @override
    def test_complete_replayed_panel(self) -> None:
        """Require one identification review and reject each substituted file."""
        super().test_complete_replayed_panel()
        outputs = Path(os.environ["TEST_UNDECLARED_OUTPUTS_DIR"])
        self.assertEqual(_review(outputs), (0, b"Identification\n"))
        with TemporaryDirectory() as temp:
            directory = Path(temp)
            for name, _ in _FILES:
                copyfile(outputs / name, directory / name)
            self.assertEqual(_review(directory), (0, b"Identification\n"))
            for name, size in _FILES:
                with self.subTest(changed=name):
                    with (directory / name).open("r+b") as stream:
                        stream.seek(size - 1)
                        original = int.from_bytes(stream.read(1))
                        stream.seek(size - 1)
                        stream.write(bytes([original ^ 1]))
                    self.assertEqual(_review(directory), (1, b""))
                    copyfile(outputs / name, directory / name)


if __name__ == "__main__":
    unittest.main()
