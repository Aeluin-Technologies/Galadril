"""Exercise an offline provider replay through a separate GOL consumer."""

import subprocess
import unittest
from json import dumps
from pathlib import Path

from amarth.trials.transfer import present

_DATA = Path(__file__).with_name("fixtures")
_SOURCE = (_DATA / "yates.oats.txt").read_bytes()
_REPORT = (_DATA / "yates.replay.json").read_bytes()
_PLAN = (Path(__file__).parents[1] / "PAIRED_TRIAL.md").read_bytes()


def _read(proposal: bytes) -> tuple[int, bytes]:
    """The executable is a fixed test dependency. No authority travels over stdin."""
    process = subprocess.run(
        [Path(__file__).with_name("review_oats")],
        input=proposal,
        capture_output=True,
        check=False,
        timeout=15,
    )
    return process.returncode, process.stdout


class TransferTest(unittest.TestCase):
    def test_refuse_plan_drift_before_replay(self) -> None:
        """A replaceable plan would allow retrospective selection."""
        with self.assertRaisesRegex(ValueError, "protocol"):
            present(_SOURCE, _PLAN + b" ", _REPORT)

    def test_replay_to_gol(self) -> None:
        """No reassignment of the same observations may preserve the receipt."""
        study = present(_SOURCE, _PLAN, _REPORT)
        self.assertEqual(study.archive.encode(), _REPORT)
        self.assertEqual(
            _read(study.model_dump_json().encode()),
            (0, b"Mechanism Identification Estimate\n"),
        )
        first, *rest = study.allocations
        low, middle, other, high = first
        for changes in (
            {"allocations": [(low, other, middle, high), *rest]},
            {"allocations": [(high, middle, other, low), *rest]},
            {"allocations": [(low, middle, other, low), *rest]},
            {"allocations": rest},
            {"allocations": list(reversed(study.allocations))},
            {"archive": study.archive.replace("positive", "negative")},
            {"archive": study.archive + " "},
            {"source": "a" * 64},
            {"plan": "b" * 64},
            {"version": 2},
            {"kind": "Deduction"},
            {"authorized": True},
            {"archive": study.archive.replace("assumed", "discovered")},
        ):
            # Corrupt the transport after the issuer has completed its checks.
            altered = dumps(
                {
                    "version": study.version,
                    "source": study.source,
                    "plan": study.plan,
                    "archive": study.archive,
                    "allocations": study.allocations,
                    **changes,
                }
            ).encode()
            self.assertEqual(_read(altered), (1, b""))
        valid = study.model_dump_json().encode()
        duplicate = valid.replace(b"{", b'{"version":1,', 1)
        for raw in (b"", valid + b" " * 33000, duplicate):
            self.assertEqual(_read(raw), (1, b""))


if __name__ == "__main__":
    unittest.main()
