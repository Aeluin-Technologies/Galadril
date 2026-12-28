"""Read the actual five-node provider outputs through a controlled GOL peer."""

import os
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from science.amarth_inference import finite_test


def _review(directory: Path) -> tuple[int, bytes]:
    """The peer owns the expected pins and reads only fixed artifact names."""
    result = subprocess.run(
        ["platform/amarth/tests/review_finite"],
        env={**os.environ, "TEST_UNDECLARED_OUTPUTS_DIR": str(directory)},
        stdin=subprocess.DEVNULL,
        capture_output=True,
        check=False,
        timeout=30,
    )
    return result.returncode, result.stdout


class FiniteReceiptTest(finite_test.FiniteTest):
    """Reuse the standalone numerical checks before reading any receipt."""

    def test_complete_replayed_panel(self) -> None:
        """Require one identification review and reject each substituted file."""
        super().test_complete_replayed_panel()
        outputs = Path(os.environ["TEST_UNDECLARED_OUTPUTS_DIR"])
        self.assertEqual(_review(outputs), (0, b"Identification\n"))
        inputs = ("finite-input.bin", "finite-exact.tsv", "finite-observed.tsv")
        for changed in inputs:
            with self.subTest(changed=changed), TemporaryDirectory() as temp:
                directory = Path(temp)
                for name in inputs:
                    original = outputs / name
                    if name == changed:
                        with (directory / name).open("wb") as stream:
                            stream.truncate(original.stat().st_size)
                    else:
                        (directory / name).symlink_to(original)
                self.assertEqual(_review(directory), (1, b""))


if __name__ == "__main__":
    unittest.main()
