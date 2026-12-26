"""Only an exact, independently granted LI cut can enter the study."""

import subprocess
import unittest
from pathlib import Path


def source(cut: int) -> bytes:
    """Load an untouched export of the synthetic LI journal."""
    return (
        Path(__file__).with_name("fixtures") / f"anchor-{cut}.json"
    ).read_bytes()


def approved(cut: int, raw: bytes) -> bool:
    """Exercise the offline GOL host at a revision chosen outside the offer."""
    process = subprocess.run(
        [Path(__file__).with_name("review_oats"), f"anchor-{cut}"],
        input=raw,
        capture_output=True,
        check=False,
        timeout=15,
    )
    if process.returncode == 1 and not process.stdout and not process.stderr:
        return False
    if process.returncode or process.stdout != b"IdentityHypothesis\n":
        raise RuntimeError("Unexpected verifier failure")
    return True


class IdentityTransferTest(unittest.TestCase):
    def test_scoped_journal_cuts(self) -> None:
        """The caller cannot roll back, substitute a model or promote a decision."""
        for cut in (1, 2):
            raw = source(cut)
            self.assertTrue(approved(cut, raw))
            for invalid in (
                source(3 - cut),
                raw + b" ",
                raw.replace(b"tenantA", b"tenantB"),
                raw.replace(b"Hypothesis", b"Accept"),
                raw.replace(b'"selectors":[11]', b'"selectors":[]'),
                raw.replace(b'"model_version":12', b'"model_version":13'),
                raw.replace(b'"valid_until":70', b'"valid_until":71'),
                raw.replace(b'"probability":0.83', b'"probability":0.73'),
                raw.replace(b'"profile":', b'"profile":null,"profile":', 1),
                b"",
                raw * 10,
            ):
                self.assertNotEqual(invalid, raw)
                self.assertFalse(approved(cut, invalid))
        self.assertFalse(approved(3, source(2)))


if __name__ == "__main__":
    unittest.main()
