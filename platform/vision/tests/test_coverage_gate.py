"""Protects unit coverage collection from Docker integration dependencies."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

import coverage_gate
import pytest


def test_unit_collection_excludes_docker_contracts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Passes only hermetic tests to pytest when the coverage gate runs."""
    unit = tmp_path / "postgres" / "test_graph.py"
    integration = tmp_path / "postgres" / "test_eskg_contract_e2e.py"
    security = tmp_path / "security" / "test_spicedb_contract.py"
    for path in (unit, integration, security):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
    for name in ("helpers.py", "tasks.py"):
        path = tmp_path / "compute" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()

    monkeypatch.setattr(
        coverage_gate, "__file__", str(tmp_path / "coverage_gate.py")
    )
    expected = sorted(
        str(path)
        for path in (
            unit,
            tmp_path / "compute" / "helpers.py",
            tmp_path / "compute" / "tasks.py",
        )
    )
    report = MagicMock(return_value=80.0)
    coverage = MagicMock(report=report)
    with (
        patch("coverage_gate.Coverage", return_value=coverage),
        patch.object(
            pytest, "main", return_value=pytest.ExitCode.OK
        ) as run_tests,
    ):
        assert coverage_gate.main() == 0

    run_tests.assert_called_once_with(
        [*expected, "-q", "--import-mode=importlib"]
    )


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "--import-mode=importlib"]))
