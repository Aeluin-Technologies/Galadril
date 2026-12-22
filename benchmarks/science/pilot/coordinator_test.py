"""Private grading and projection invariants on synthetic inputs only."""

import csv
import json
import unittest
from datetime import datetime, timedelta
from hashlib import sha256
from io import BytesIO, StringIO, TextIOWrapper
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zipfile import ZipFile

from science.causrca.channels import CHANNELS
from science.contracts import Edge
from science.pilot import windows
from science.pilot.coordinator import assess, main, trials
from science.pilot.design import Trial
from science.river_eval import Series


def _reply(case: Trial, **prediction: object) -> bytes:
    return json.dumps(
        dict(sha256=sha256(case.encode()).hexdigest(), prediction=prediction)
    ).encode()


def _machine(path: Path) -> str:
    nodes = sorted(CHANNELS)
    events = StringIO()
    writer = csv.writer(events)
    writer.writerow(("time_s", "node", "value", "type"))
    for name in nodes:
        kind = CHANNELS[name]
        if kind != "Categorical":
            value = "True" if kind in {"Alarm", "Binary"} else "1"
            writer.writerow(("0", name, value, kind))
    start = events.getvalue()
    writer.writerow(
        (
            "256",
            nodes[14],
            "False" if CHANNELS[nodes[14]] in {"Alarm", "Binary"} else "2",
            CHANNELS[nodes[14]],
        )
    )
    with ZipFile(path, "w") as archive:
        archive.writestr("real_op/dataset_real_op_31410.csv", events.getvalue())
        archive.writestr(
            "expert_graph/all_edges.csv",
            f"source_label,target_label\n{nodes[14]},{nodes[34]}\n{nodes[14]},{nodes[42]}\n",
        )
        for group in (22, 28, 35):
            root = f"dig_twin/exp_coolant/exp_{group}"
            archive.writestr(
                f"{root}/exp_{group}_description.json",
                json.dumps(dict(manipulatedVars=[nodes[5]])),
            )
            for run in (1, 2):
                prefix = f"{root}/run_{run}"
                archive.writestr(
                    f"{prefix}/causes.json", '{"diagnosis_at":25.1}'
                )
                archive.writestr(
                    f"{prefix}/faultDataset_coolant_exp{group}_run_{run}.csv",
                    start if run == 1 else "time_s,node,value,type\n",
                )
    return sha256(path.read_bytes()).hexdigest()


def _windows(folder: Path) -> Path:
    folder.mkdir()
    dates = tuple(
        (datetime(2024, 1, 1) + timedelta(minutes=15 * i)).isoformat()
        for i in range(132)
    )
    pins = folder / "pins"
    with pins.open("w", encoding="utf-8") as manifest:
        for i in range(2):
            rows = tuple(
                (float(j), None if i == 0 else float(j + 1))
                for j in range(len(dates))
            )
            data = (
                Series(timestamps=dates, values=rows).model_dump_json().encode()
            )
            name = f"window-{i}.json"
            (folder / name).write_bytes(data)
            print(sha256(data).hexdigest(), "./" + name, file=manifest)
    return pins


class CoordinatorTest(unittest.TestCase):
    def test_scenario_split_and_expert_access(self) -> None:
        with TemporaryDirectory() as work:
            folder = Path(work)
            source = folder / "synthetic.zip"
            with patch("science.causrca.reader._DIGEST", _machine(source)):
                discovery, hydraulics, probe = trials(
                    source, folder, "discovery"
                )
                self.assertEqual(
                    (discovery.key, hydraulics.key, probe.key),
                    ("coolant", "hydraulics", "probe"),
                )
                self.assertEqual(len(discovery.training), 1024)
                self.assertEqual(discovery.training[-1].timestamp, "255.75")
                self.assertNotIn("x5", dict(discovery.training[0].values))
                reverse = _reply(
                    discovery, edges=[dict(source="x34", target="x14", lag=2)]
                )
                self.assertEqual(
                    assess(source, folder, discovery, reverse)["shd"], 1
                )
                blind, missing = trials(source, folder, "autonomous")
                expert, other = trials(source, folder, "expert")
                self.assertTrue(missing.unavailable and other.unavailable)
                self.assertEqual(
                    assess(source, folder, missing, b"")["status"],
                    "incomplete_input",
                )
                self.assertIn("exp_35/", blind.key)
                self.assertEqual(blind.key, expert.key)
                self.assertEqual(blind.expert, ())
                self.assertEqual(expert.expert, (Edge("x14", "x34", 0),))
                self.assertEqual(blind.incident, expert.incident)
                self.assertEqual(len(blind.incident), 80)
                self.assertEqual(blind.incident[-1].timestamp, "25")
                names = list(dict(expert.training[0].values))
                names.remove("x5")
                outcome = assess(
                    source,
                    folder,
                    expert,
                    _reply(expert, ranking=["x5", *names]),
                )
                self.assertEqual(outcome["eligible"], True)
                self.assertEqual(
                    outcome["scores"],
                    {k: dict(hit=True, ap=1.0) for k in (1, 3, 5)},
                )
                refusal = assess(
                    source, folder, blind, _reply(blind, error="rank_deficient")
                )
                self.assertEqual(refusal["status"], "rejected")
                self.assertNotIn("scores", refusal)

    def test_pinned_forecast_and_truncation(self) -> None:
        with TemporaryDirectory() as work:
            folder = Path(work)
            frozen = folder / "frozen"
            with (
                patch.object(windows, "PINS", _windows(frozen)),
                patch.object(windows, "RIVERS", windows.RIVERS[:2]),
            ):
                missing, first, second, third, fourth = trials(
                    folder, folder, "forecast"
                )
                self.assertTrue(missing.unavailable)
                self.assertEqual(
                    (first.order, second.order, third.order, fourth.order),
                    (0, 3, 0, 3),
                )
                self.assertEqual(first.targets, (128.0, 129.0, 130.0, 131.0))
                self.assertEqual(third.targets, (129.0, 130.0, 131.0, 132.0))
                self.assertEqual(first.training[-1].values, (("x0", "127.0"),))
                reply = _reply(first, points=[127.0] * 4)
                report = assess(folder, folder, first, reply)
                self.assertEqual(
                    report["absolute_errors"], [1.0, 2.0, 3.0, 4.0]
                )
                self.assertEqual(
                    report["prediction_sha256"], sha256(reply).hexdigest()
                )
                with self.assertRaises(ValueError):
                    assess(folder, folder, third, reply)
                (frozen / "window-1.json").write_bytes(b"{}")
                with self.assertRaisesRegex(
                    ValueError, "Unexpected prepared series"
                ):
                    tuple(trials(folder, folder, "forecast"))

    def test_cohort_link_cannot_redirect_pinned_windows(self) -> None:
        with TemporaryDirectory() as work:
            folder = Path(work)
            actual = folder / "elsewhere"
            with patch.object(windows, "PINS", _windows(actual)):
                (folder / "frozen").symlink_to(actual, target_is_directory=True)
                with self.assertRaises(ValueError):
                    next(trials(folder, folder, "forecast"))

    def test_private_stream_aligns_only_available_predictions(self) -> None:
        with TemporaryDirectory() as work:
            folder = Path(work)
            with (
                patch.object(windows, "PINS", _windows(folder / "frozen")),
                patch.object(windows, "RIVERS", windows.RIVERS[:2]),
                patch("science.pilot.coordinator.release", return_value=folder),
            ):
                args = ["forecast", work, work]
                stream = BytesIO()
                with (
                    TextIOWrapper(stream, encoding="utf-8") as writer,
                    patch("sys.stdout", writer),
                ):
                    main(["prepare", *args])
                    writer.flush()
                    requests = stream.getvalue().splitlines()
                jobs = [
                    case
                    for case in trials(folder, folder, "forecast")
                    if not case.unavailable
                ]
                self.assertEqual(requests, [job.encode() for job in jobs])
                answers = [
                    _reply(job, points=job.targets) + b"\n" for job in jobs
                ]
                valid = b"".join(answers)
                output = StringIO()
                with (
                    TextIOWrapper(BytesIO(valid)) as reader,
                    patch("sys.stdin", reader),
                    patch("sys.stdout", output),
                ):
                    main(["grade", *args])
                self.assertEqual(
                    output.getvalue().count('"status": "incomplete_input"'), 1
                )
                self.assertEqual(
                    output.getvalue().count('"status": "measured"'), 4
                )
                for broken in (
                    b"".join(answers[:-1]),
                    valid + answers[0],
                    b"x" * 65537,
                ):
                    with (
                        TextIOWrapper(BytesIO(broken)) as reader,
                        patch("sys.stdin", reader),
                        self.assertRaises(ValueError),
                    ):
                        main(["grade", *args])

    def test_unknown_study_is_closed(self) -> None:
        with self.assertRaisesRegex(ValueError, "Unknown study"):
            trials(Path("."), Path("."), "other")
        with self.assertRaisesRegex(ValueError, "Expected prepare or grade"):
            main(["other", "river", ".", "."])


if __name__ == "__main__":
    unittest.main()
