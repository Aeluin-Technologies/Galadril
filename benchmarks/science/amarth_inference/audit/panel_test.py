"""Panel identity and disagreement classification before scientific comparison."""

import subprocess
import unittest
from hashlib import sha256

from science.amarth_inference.audit.panel import cases, decode


class PanelTest(unittest.TestCase):
    def test_archived_native_verdicts(self) -> None:
        """Check all six passes against the archived timing-free digest."""
        replay = subprocess.run(
            ["benchmarks/science/amarth_inference/replay"],
            check=True,
            capture_output=True,
            encoding="ascii",
            timeout=30,
        )
        lines = replay.stdout.splitlines()
        self.assertEqual(len(lines), 6 * 768)
        transcript = sha256()
        for start in range(0, len(lines), 768):
            decisions = decode("\n".join(lines[start : start + 768]))
            for (mask, x, y, conditional), (
                positive,
                _,
                _,
            ) in decisions.items():
                key = f"{mask} {x} {y} {int(conditional)} {int(positive)}\n"
                transcript.update(key.encode("ascii"))
        self.assertEqual(
            transcript.hexdigest(),
            "c43bd0cf796eae49a5c06aeb78fe69d61ee36457a56e8414d6c486491a68c558",
        )

    def test_complete_ordered_roles(self) -> None:
        """All isolates, bows, directions and conditional roles are retained."""
        keys = set(cases())
        self.assertEqual(len(keys), 768)
        self.assertIn((0, 2, 0, False), keys)
        self.assertIn((13, 0, 2, True), keys)

    def test_invalid_replay_never_becomes_nonidentification(self) -> None:
        """Missing, duplicate, malformed and incomplete decisions are errors."""
        for data in ["", "8 0 1 1 incomplete 2 3", "0 0 1 0 1 2 3\n" * 768]:
            with self.assertRaises(ValueError):
                decode(data)


if __name__ == "__main__":
    unittest.main()
