"""Contract checks for the private CausalRivers boundary."""

import unittest
from contextlib import chdir
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from pydantic import ValidationError

from science.river_eval import Batch, Series, score
from science.river_eval.reference import _PINS, _verified


class ProtocolTest(unittest.TestCase):
    def test_isolate_truth(self) -> None:
        with self.assertRaises(ValidationError):
            Series.model_validate_json(
                '{"timestamps":["2019-01-01","2019-01-02","2019-01-03"],'
                '"values":[[1,2],[3,4],[5,6]],"labels":[]}'
            )

    def test_require_chronology(self) -> None:
        with self.assertRaises(ValidationError):
            Series(timestamps=("2019-01-01",) * 3, values=((1.0, 2.0),) * 3)

    def test_avoid_threshold_grid_exhaustion(self) -> None:
        with self.assertRaises(ValidationError):
            Batch(
                predictions=(((0.0, 1.0), (1.00000000001, 0.0)),),
                labels=(((0, 1), (0, 0)),),
            )

    def test_joint_threshold_grid(self) -> None:
        with self.assertRaises(ValidationError):
            Batch(
                predictions=tuple(
                    ((0.0, x), (x, 0.0)) for x in (1.0, 1.00000000001)
                ),
                labels=(((0, 1), (0, 0)),) * 2,
            )

    def test_shapes(self) -> None:
        for wrong in ("[[[0,1],[1,0]]]", "[[[1,1],[0,0]]]", "[[[0,1]]]", "[]"):
            with self.subTest(wrong=wrong), self.assertRaises(ValidationError):
                Batch.model_validate_json(
                    '{"predictions":[[[0,1],[0,0]]],"labels":' + wrong + "}"
                )

    def test_pinned_source_rejects_aliases_and_suffixes(self) -> None:
        key = "tools/scoring_tools.py"
        data = b"x" * 65536
        with (
            TemporaryDirectory() as work,
            patch.dict(_PINS, {key: sha256(data).hexdigest()}),
        ):
            root = Path(work).resolve(strict=True)
            folder = root / "tools"
            folder.mkdir()
            source = root / key
            source.write_bytes(data)
            self.assertEqual(_verified(root, key), data)
            with chdir(root):
                self.assertEqual(_verified(Path("."), key), data)
            with self.subTest("suffix"), self.assertRaises(ValueError):
                source.write_bytes(data + b"x")
                _verified(root, key)
            copy = root / "copy"
            copy.write_bytes(data)
            source.unlink()
            source.symlink_to(copy)
            with self.subTest("file link"), self.assertRaises(ValueError):
                _verified(root, key)
            source.unlink()
            source.write_bytes(data)
            folder.rename(root / "alias")
            folder.symlink_to(root / "alias", target_is_directory=True)
            with self.subTest("directory link"), self.assertRaises(ValueError):
                _verified(root, key)

    def test_source_pins_precede_execution(self) -> None:
        batch = Batch(
            predictions=(((0.0, 1.0), (0.0, 0.0)),), labels=(((0, 1), (0, 0)),)
        )
        with TemporaryDirectory() as work:
            root = Path(work).resolve(strict=True)
            (root / "tools").mkdir()
            (root / "tools" / "scoring_tools.py").write_text(
                "raise AssertionError()"
            )
            with self.assertRaises(ValueError):
                score(root, batch)


if __name__ == "__main__":
    unittest.main()
