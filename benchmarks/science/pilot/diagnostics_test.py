"""The replay must expose scientific differences without dumping the corpus."""

import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory

from science.pilot.diagnostics import describe


class DiagnosticsTest(unittest.TestCase):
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
