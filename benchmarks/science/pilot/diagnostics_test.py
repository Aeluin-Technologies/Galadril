"""The replay must expose scientific differences without dumping the corpus."""

import unittest
from contextlib import redirect_stdout
from hashlib import sha256
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory

from science.pilot.diagnostics import control_changes, describe, var_scores


class DiagnosticsTest(unittest.TestCase):
    def test_control_drift_never_echoes_arbitrary_keys_or_text(self) -> None:
        with TemporaryDirectory() as work:
            folder = Path(work)
            before = folder / "baseline.jsonl"
            after = folder / "replay.jsonl"
            before.write_text('{"Prec@1":0.1,"private":7}\n')
            after.write_text('{"Prec@1":0.3,"private":8}\n')
            with redirect_stdout(StringIO()) as log:
                control_changes(before, after)
            self.assertEqual(
                log.getvalue(), "baseline.jsonl[0] Prec@1 0.1 -> 0.3\n"
            )
            after.write_text('{"Prec@1":"DO_NOT_LOG"}\n')
            with self.assertRaisesRegex(ValueError, "Invalid control metric"):
                control_changes(before, after)

    def test_var_scores_require_frozen_matrices(self) -> None:
        with TemporaryDirectory() as work:
            folder = Path(work)
            frozen = folder / "frozen"
            frozen.mkdir()
            for index in range(1, 5):
                (frozen / f"var-{index}.json").write_bytes(b"matrix")
                (folder / f"score-{index}.json").write_text(
                    '{"prediction_sha256":"'
                    + sha256(b"matrix").hexdigest()
                    + '","scores":{"AUROC":0.25}}'
                )
            self.assertEqual(var_scores(folder), (0.25,) * 4)
            (frozen / "var-2.json").write_bytes(b"swapped")
            with self.assertRaises(ValueError):
                var_scores(folder)

    def test_only_aggregate_results_and_integrity_evidence_escape(self) -> None:
        with TemporaryDirectory() as work:
            folder = Path(work)
            reports = folder / "expected"
            reports.mkdir()
            for root, n in ((folder, 2), (reports, 1)):
                (root / "discovery.json").write_text(
                    '[{"key":"probe","status":"measured","shd":2,'
                    '"topology":{"tp":1,"fp":2,"fn":1,"f1":0.4},'
                    '"private":"DO_NOT_LOG"}]'
                )
                (root / "forecast.json").write_text(
                    '[{"status":"measured","input_sha256":"DO_NOT_LOG",'
                    f'"metrics":{{"mae":{n},"rmse":{n}}}}}]'
                )
            with redirect_stdout(StringIO()) as log:
                describe(reports, folder)
            self.assertNotIn("DO_NOT_LOG", log.getvalue())
            self.assertIn("probe", log.getvalue())
            self.assertIn("max_mae_delta=1.0", log.getvalue())
            self.assertIn("max_rmse_delta=1.0", log.getvalue())

    def test_forecast_deltas_require_matching_inputs(self) -> None:
        with TemporaryDirectory() as work:
            root = Path(work)
            expected = root / "expected"
            expected.mkdir()
            for folder in (root, expected):
                (folder / "discovery.json").write_text("[]")
                (folder / "forecast.json").write_text(
                    '[{"status":"measured","metrics":{"mae":1,"rmse":1},'
                    f'"input_sha256":"{folder.name}"}}]'
                )
            with redirect_stdout(StringIO()) as log:
                describe(expected, root)
            self.assertIn("unpaired=1", log.getvalue())
            self.assertNotIn("max_mae_delta=0", log.getvalue())


if __name__ == "__main__":
    unittest.main()
