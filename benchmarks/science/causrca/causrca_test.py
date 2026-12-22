"""Check the blind projection and causal alignment policy independently."""

import random
import unittest
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from science.causrca import alias, regularize, verified_archive
from science.causrca.reader import changes, recording
from science.contracts import Observation, csv_bytes


class ProjectionTest(unittest.TestCase):
    def test_silent_prefix_through_private_cut(self) -> None:
        """A long silence preserves the latest state at every eligible tick."""
        rows = [
            Observation(0, "0.01", (("x0", "False"),)),
            Observation(1, "1.885", (("x0", "True"),)),
        ]
        grid = list(regularize(rows, ("x0",), 250, cutoff=Decimal("182.869")))
        self.assertEqual(len(grid), 731)
        self.assertEqual(grid[-1].timestamp, "182.75")
        self.assertEqual(grid[-1].values, (("x0", "1"),))
        with self.assertRaisesRegex(ValueError, "after decision"):
            list(regularize(rows, ("x0",), 250, cutoff=Decimal("1.884")))

    def test_archive_link_rejected_before_digest(self) -> None:
        with TemporaryDirectory() as work:
            root = Path(work)
            outside = root / "other"
            outside.write_bytes(b"bad")
            source = root / "dataset_causRCA.zip"
            source.symlink_to(outside)
            with (
                patch("science.causrca.reader.hashlib.sha256") as digest,
                self.assertRaises(ValueError),
            ):
                verified_archive(source)
            digest.assert_not_called()

    def test_artifact_before_decode(self) -> None:
        """A renamed archive must fail its digest before ZIP parsing."""
        with TemporaryDirectory() as folder:
            path = Path(folder) / "dataset_causRCA.zip"
            path.write_bytes(b"bad")
            with self.assertRaisesRegex(ValueError, "Unexpected causRCA"):
                verified_archive(path)

    def test_cut(self) -> None:
        """Retain publication ties at the cut and hide all later values."""
        events = (
            b"time_s,node,value,type\n"
            b"0.5,CBC_close,True,Binary\n"
            b"0.5,CBC_close,False,Binary\n"
            b"0.501,CBC_close,True,Binary\n"
        )
        self.assertEqual(len(list(changes(BytesIO(events), Decimal("0.5")))), 2)

    def test_equal_times(self) -> None:
        """Do not combine two changes to the same signal."""
        events = b"time_s,node,value,type\n0.0,HP_Pump_Ok,True,Binary\n0.0,HP_Pump_Ok,False,Binary\n"
        rows = list(changes(BytesIO(events)))
        self.assertEqual([r.timestamp for r in rows], ["0.0", "0.0"])
        self.assertEqual(
            [dict(r.values)["x13"] for r in rows], ["True", "False"]
        )
        self.assertNotIn(b"HP_Pump", csv_bytes(rows))
        self.assertEqual(alias("HP_Pump_Ok"), "x13")

    def test_invalid_changes(self) -> None:
        """Reject retrograde clocks, unknown signals and malformed values."""
        for line in (
            "0,CBC_close,True,Binary",
            "2,causes,True,Binary",
            "1,CBC_close,False,Counter",
            "1,Spd_ActPos_X,nan,Continuous",
        ):
            with self.assertRaises(ValueError):
                list(
                    changes(
                        BytesIO(
                            b"time_s,node,value,type\n1,CBC_close,True,Binary\n"
                            + line.encode()
                        )
                    )
                )

    def test_holdout(self) -> None:
        """All runs in a joint fault scenario share the same partition."""

        def joint(n: int) -> str:
            return f"dig_twin/exp_probe/exp_2_3/run_{n}/faultDataset_probe_exp2_run_{n}.csv"

        self.assertEqual(
            {recording(joint(n)).split for n in range(1, 9)}, {"train"}
        )
        for name in (
            "real_op/../causes.json",
            joint(1).replace("exp2_", "exp3_"),
            "expert_graph/all_nodes.csv",
        ):
            with self.assertRaises(ValueError):
                recording(name)

    def test_as_of(self) -> None:
        """Only observations available at a grid boundary can contribute."""
        rng = random.Random(8311)
        for _ in range(30):
            times = sorted(rng.randrange(1, 15) for _ in range(17))
            rows = [
                Observation(i, str(t), (("x72", str(i)),))
                for i, t in enumerate(times)
            ]
            grid = list(regularize(rows, ("x72",)))
            self.assertEqual(
                [dict(r.values)["x72"] for r in grid],
                [
                    str(max(i for i, t in enumerate(times) if t <= boundary))
                    for boundary in range(min(times), max(times) + 1)
                ],
            )

    def test_no_backfill(self) -> None:
        """Missing initial values stay unknown until a publication arrives."""
        rows = [
            Observation(0, "0", (("x0", "True"), ("x1", ""))),
            Observation(1, "1.7", (("x0", ""), ("x1", "False"))),
            Observation(2, "2.1", (("x0", "False"), ("x1", ""))),
        ]
        self.assertEqual(
            [r.values for r in regularize(rows, ("x0", "x1"))],
            [(("x0", "1"), ("x1", "0"))],
        )
        with self.assertRaises(ValueError):
            list(regularize(rows, ("x60",)))


if __name__ == "__main__":
    unittest.main()
