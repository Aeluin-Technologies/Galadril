"""Known-answer contracts for offline execution without data or network."""

import csv
import subprocess
import sys
import unittest
from contextlib import chdir, redirect_stdout
from hashlib import sha256
from io import BytesIO, StringIO, TextIOWrapper
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zipfile import ZipFile

from pydantic import JsonValue, TypeAdapter

from science.causrca import reader
from science.causrca_eval import reference, runner, worker

_ROW = TypeAdapter(dict[str, JsonValue])
_SYSTEMS = {
    "coolant": (22, 28, 35),
    "hydraulics": (8, 18, 20),
    "probe": (1, 6, 7),
}
_ARCHIVE = Path("/private/tmp/synthetic.zip")


def _archive(source: Path) -> ZipFile:
    """Supply one recording per system per partition at the pinned input seam."""
    if source != _ARCHIVE:
        raise ValueError("Unexpected source")
    data = BytesIO()
    with ZipFile(data, "w") as archive:
        archive.writestr(
            "expert_graph/all_edges.csv",
            "source_label,target_label\nCBC_Closed,CBC_close\n",
        )
        for system, scenarios in _SYSTEMS.items():
            for case in scenarios:
                folder = f"dig_twin/exp_{system}/exp_{case}"
                archive.writestr(
                    f"{folder}/exp_{case}_description.json",
                    '{"manipulatedVars":["CBC_Closed"]}',
                )
                archive.writestr(
                    f"{folder}/run_1/causes.json", '{"diagnosis_at":2}'
                )
                archive.writestr(
                    f"{folder}/run_1/faultDataset_{system}_exp{case}_run_1.csv",
                    "time_s,node,value,type\n1,CBC_Closed,True,Binary\n2,CBC_close,False,Binary\n3,CBC_Closed,False,Binary\n",
                )
    return ZipFile(data)


def _published(directory: Path) -> None:
    labels = [
        f"exp_{system}_{metric}@{k}"
        for system in _SYSTEMS
        for metric in ("Prec", "MAP")
        for k in (1, 3, 5)
    ]
    with (directory / "published.csv").open("w", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["model", *labels])
        for model in (
            "TimeRecency_BaselineUnsupervisedRCA",
            "CausalPrioTimeRecencyRCA",
        ):
            writer.writerow([model, *([1] * len(labels))])
    (directory / "worker.py").write_text("fixture")


class _Model:
    def predict(self, path: str, cut: float) -> object:
        if cut != 2 or Path(path).read_text() != (
            "time_s,node,value,type\n1,v000,True,Binary\n2,v001,False,Binary\n"
        ):
            raise ValueError("Incorrect cut, alias or schema")
        return ["v000", "v001"]


class RunnerTest(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = Path(self.enterContext(TemporaryDirectory()))
        _published(self.directory)
        self.enterContext(patch.object(reference, "verified_archive", _archive))
        self.enterContext(patch.object(reader, "verified_archive", _archive))
        self.calls = 0
        self.probes = 0
        self.denied = True
        self.output: bytes | None = None
        self.precision = 1
        self.mean = 1.0

    def _sandbox(
        self,
        args: list[str],
        *,
        cwd: Path,
        env: dict[str, str],
        timeout: int,
        check: bool,
        capture_output: bool,
    ) -> subprocess.CompletedProcess[bytes]:
        self.assertEqual(args[0], "/usr/bin/sandbox-exec")
        self.assertEqual(env, {})
        self.assertTrue(capture_output)
        if not check:
            self.probes += 1
            self.assertEqual(args[-1], str(_ARCHIVE))
            return subprocess.CompletedProcess(
                args, 1 if self.denied else 0, b"", b"PermissionError"
            )
        self.assertEqual(timeout, 60)
        self.assertEqual(self.probes, self.calls + 1)
        self.assertEqual(args[-1], "worker.py")
        self.calls += 1
        self.assertEqual([p.name for p in cwd.glob("case*")], ["case000.csv"])
        self.assertEqual((cwd / "edges.csv").exists(), self.calls > 9)

        def informed(edges: list[tuple[str, str]]) -> _Model:
            self.assertEqual(edges, [("v000", "v001")])
            return _Model()

        with chdir(cwd), redirect_stdout(StringIO()) as output:
            worker.predict_cases(_Model, informed)
        return subprocess.CompletedProcess(
            args,
            0,
            output.getvalue().encode() if self.output is None else self.output,
            b"",
        )

    def _ranking(self) -> list[dict[str, JsonValue]]:
        def counters(actual: list[str], guesses: list[str]) -> dict[str, int]:
            self.assertEqual(actual, ["x0"])
            self.assertEqual(guesses, ["x0", "x1"])
            return {f"in_{k}": self.precision for k in (1, 3, 5)}

        with (
            patch.object(sys, "argv", ["reference", str(_ARCHIVE)]),
            patch.object(subprocess, "run", self._sandbox),
            redirect_stdout(StringIO()) as output,
        ):
            runner.run(
                counters,
                lambda a, p, k: self.mean,
                lambda a, b: {},
                self.directory,
            )
        return [
            _ROW.validate_json(line) for line in output.getvalue().splitlines()
        ]

    def test_worker_binding_preserves_the_original_ranking_bytes(self) -> None:
        root = self.directory / "batches"
        runner.project_batches(_ARCHIVE, root)
        for batch, informed in ((0, False), (9, True)):
            with (
                chdir(root / str(batch)),
                redirect_stdout(StringIO()) as output,
            ):
                worker.predict_cases(_Model, lambda edges: _Model(), bind=True)
                digest = sha256(Path("case000.csv").read_bytes()).hexdigest()
            line = output.getvalue().encode()
            self.assertEqual(
                runner.bound_response(line, 0, informed, digest),
                b'["v000", "v001"]',
            )
            with self.assertRaises(ValueError):
                runner.bound_response(line, 0, not informed, digest)

    def test_isolated_batches_match_host_scoring(self) -> None:
        """All splits travel separately with no truth or peer inputs."""
        root = self.directory / "batches"
        runner.project_batches(_ARCHIVE, root)
        self.assertEqual(len(list(root.iterdir())), 18)
        for i in range(18):
            files = {path.name for path in (root / str(i)).iterdir()}
            expected = {"case000.csv"}
            if i >= 9:
                expected.add("edges.csv")
            self.assertEqual(files, expected)
            self.assertNotIn("3,", (root / str(i) / "case000.csv").read_text())
            (root / f"{i}.out").write_bytes(b'["v000","v001"]\n')
        with redirect_stdout(StringIO()) as output:
            runner.grade_batches(
                _ARCHIVE,
                self.directory / "published.csv",
                root,
                lambda a, p: {f"in_{k}": 1 for k in (1, 3, 5)},
                lambda a, p, k: 1.0,
            )
        rows = [
            _ROW.validate_json(line) for line in output.getvalue().splitlines()
        ]
        self.assertEqual(rows, self._ranking())
        (root / "0.out").write_bytes(b'["v000"]\n["v000"]\n')
        with self.assertRaises(ValueError):
            runner.grade_batches(
                _ARCHIVE,
                self.directory / "published.csv",
                root,
                lambda a, p: {},
                lambda a, p, k: 1.0,
            )

    def test_projection_refuses_linked_partition_and_existing_output(
        self,
    ) -> None:
        root = self.directory / "batches"
        root.mkdir()
        partition = root / "0"
        partition.symlink_to(self.directory, target_is_directory=True)
        with self.assertRaises(ValueError):
            runner.project_batches(_ARCHIVE, root)
        self.assertFalse((self.directory / "case000.csv").exists())

        partition.unlink()
        partition.mkdir()
        case = partition / "case000.csv"
        case.write_bytes(b"reserved")
        with self.assertRaises(FileExistsError):
            runner.project_batches(_ARCHIVE, root)
        self.assertEqual(case.read_bytes(), b"reserved")

    def test_grading_refuses_linked_predictions(self) -> None:
        answer = self.directory / "answer"
        answer.write_bytes(b'["v000"]\n')
        (self.directory / "0.out").symlink_to(answer)
        with self.assertRaises(ValueError):
            runner.grade_batches(
                _ARCHIVE,
                self.directory / "published.csv",
                self.directory,
                lambda a, p: {},
                lambda a, p, k: 1.0,
            )

    def test_scoped_projection(self) -> None:
        """Check model isolation, inclusive cutoff, score and denominator."""
        rows = self._ranking()
        self.assertEqual((self.probes, self.calls, len(rows)), (18, 18, 12))
        for row in rows:
            cohort = row["split"] == "all"
            self.assertEqual(row["runs"], 3 if cohort else 1)
            self.assertEqual(row["Prec@1"], 1)
            self.assertEqual(row["MAP@3"], 1)
            self.assertEqual(row["published_match"], True if cohort else None)

    def test_archive_access_prevents_model_execution(self) -> None:
        self.denied = False
        with self.assertRaisesRegex(ValueError, "label isolation"):
            self._ranking()
        self.assertEqual(self.calls, 0)

    def test_errors_are_not_successes(self) -> None:
        for response in (
            b"",
            b'["v000","v000"]',
            b'["v111"]',
            b'["z000","v001"]',
            b'["v0","v001"]',
            b"[]",
        ):
            with self.subTest(response=response), self.assertRaises(ValueError):
                self.calls = self.probes = 0
                self.output = response
                self._ranking()

    def test_convention_drift(self) -> None:
        self.precision = 0
        with self.assertRaisesRegex(ValueError, "hit convention"):
            self._ranking()
        self.calls = self.probes = 0
        self.precision = 1
        self.mean = 0
        with self.assertRaisesRegex(ValueError, "MAP convention"):
            self._ranking()

    def _discovery(self, body: bytes) -> str:
        def graph(
            predicted: list[list[int]], expected: list[list[int]]
        ) -> dict[str, float]:
            self.assertEqual(predicted, [[0, 0, 1], [0, 0, 0], [0, 0, 0]])
            self.assertEqual(expected, [[0, 0, 0], [0, 0, 0], [1, 0, 0]])
            return {"shd": 1, "F1": float("nan")}

        with (
            TextIOWrapper(BytesIO(body)) as stream,
            patch.object(sys, "argv", ["reference", str(_ARCHIVE), "--graph"]),
            patch.object(sys, "stdin", stream),
            redirect_stdout(StringIO()) as output,
        ):
            runner.run(
                lambda a, p: {}, lambda a, p, k: 0, graph, self.directory
            )
        return output.getvalue()

    def test_archive_boundary_precedes_graph_grading(self) -> None:
        for path in ("/private/tmp-other/data.zip", "/private/tmp/../data.zip"):
            with (
                self.subTest(path=path),
                patch.object(sys, "argv", ["reference", path, "--graph"]),
                TextIOWrapper(BytesIO(b"{}")) as stream,
                patch.object(sys, "stdin", stream),
                self.assertRaisesRegex(ValueError, "protected inputs"),
            ):
                runner.run(
                    lambda a, p: {},
                    lambda a, p, k: 0,
                    lambda a, b: {},
                    self.directory,
                )

    def test_discovery_preserves_node_order(self) -> None:
        result = self._discovery(
            b'{"channels":["x1","x2","x0"],"edges":[["x1","x0"]]}'
        )
        self.assertEqual(_ROW.validate_json(result), {"shd": 1, "F1": None})

    def test_reject_invalid_graphs(self) -> None:
        for body in (
            b" " * 1_048_577,
            b'{"channels":[],"edges":[]}',
            b'{"channels":["x0","x0"],"edges":[]}',
            b'{"channels":["x2","x3"],"edges":[]}',
            b'{"channels":["x0","x1"],"edges":[["x0","x0"]]}',
            b'{"channels":["x0","x1"],"edges":[["x0","x3"]]}',
            b'{"channels":["x0","x1"],"edges":[["x0","x1"],["x0","x1"]]}',
        ):
            with self.assertRaises(ValueError):
                self._discovery(body)


if __name__ == "__main__":
    unittest.main()
