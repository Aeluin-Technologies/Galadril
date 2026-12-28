"""Read the actual five-node provider outputs through a controlled GOL peer."""

import subprocess
import unittest
from typing import override

from science.amarth_inference import finite_test
from science.evidence import output_directory
from science.files import regular_reader

_FILES = (
    ("finite-input.bin", 131072),
    ("finite-exact.tsv", 366736),
    ("finite-observed.tsv", 524547),
)


def _field(name: str, size: int) -> bytes:
    directory = output_directory()
    with regular_reader(directory / name, root=directory) as stream:
        raw = stream.read(size + 1)
    if len(raw) != size:
        raise ValueError("unexpected finite artifact size")
    return raw


def _review(envelope: bytes) -> tuple[int, bytes]:
    """Send the three fixed-size fields to the independently pinned peer."""
    result = subprocess.run(
        ["platform/amarth/tests/review_finite"],
        input=envelope,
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
        original = b"".join(_field(name, size) for name, size in _FILES)
        self.assertEqual(_review(original), (0, b"Identification\n"))
        end = 0
        for name, size in _FILES:
            end += size
            with self.subTest(changed=name):
                altered = bytearray(original)
                altered[end - 1] ^= 1
                self.assertEqual(_review(bytes(altered)), (1, b""))
        self.assertEqual(_review(original[:-1]), (1, b""))
        self.assertEqual(_review(original + b"\x00"), (1, b""))
        self.assertEqual(_review(original), (0, b"Identification\n"))


if __name__ == "__main__":
    unittest.main()
