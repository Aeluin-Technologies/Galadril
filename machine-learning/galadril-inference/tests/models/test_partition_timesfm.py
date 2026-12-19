"""Contract checks for the CPU partition forecaster without downloading weights."""

from collections.abc import Mapping, Sequence
from hashlib import sha256
from pathlib import Path
from typing import NamedTuple

import numpy as np
import pytest
from galadril_inference.common.exceptions import ModelLoadError
from galadril_inference.models.temporal import partition
from galadril_inference.models.temporal.partition import PartitionTimesFM
from galadril_inference.partition.contracts import Forecast, Plan, Snapshot
from galadril_inference.partition.execution import execute
from numpy.typing import NDArray


def test_missing_artifact_preserves_the_io_failure(tmp_path: Path) -> None:
    with pytest.raises(ModelLoadError, match="integrity") as failure:
        PartitionTimesFM().load(str(tmp_path))
    assert isinstance(failure.value.__cause__, FileNotFoundError)


def test_rejects_unverified_artifact(tmp_path: Path) -> None:
    (tmp_path / "model.onnx").write_bytes(b"corrupt")
    with pytest.raises(ModelLoadError, match="integrity"):
        PartitionTimesFM().load(str(tmp_path))


@pytest.mark.parametrize("tick", [33, 30, 31.5])
def test_rejects_irregular_or_insufficient_history(tick: float) -> None:
    plan = Plan.model_validate(
        {
            "features": ["x"],
            "forecast": {"tick": "t", "step": 1, "horizon": 4},
            "axes": [{"field": "region", "kind": "category"}],
            "version": "2.5.0",
        }
    )
    rows = Snapshot.model_validate(
        [{"x": i, "t": i if i < 31 else tick, "region": "a"} for i in range(32)]
    )
    with pytest.raises(ValueError, match="history|Unsafe forecast tick"):
        execute(PartitionTimesFM(), plan, rows)


class _Input(NamedTuple):
    shape: tuple[int, int]
    name: str = "past_values"


class _Graph:
    shape: tuple[int, int] = (2, 35)
    leads = 128

    def get_inputs(self) -> Sequence[_Input]:
        return [_Input(self.shape)]

    def run(
        self,
        names: Sequence[str] | None,
        feed: Mapping[str, NDArray[np.generic]],
        /,
    ) -> Sequence[object]:
        assert names is None
        values = feed["past_values"]
        assert values.shape == (2, 35)
        assert np.array_equal(values[0, :], values[1, :])
        assert np.array_equal(values[0, :4], np.full(4, 2.0))
        curves = np.broadcast_to(
            np.arange(10, dtype=np.float32)[::-1], (2, 128, 10)
        )
        return [np.zeros(1), np.ones((2, self.leads)), curves]


def test_export_contract_and_rearrangement(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify padding, duplicate-tick pooling and untrusted export shapes."""
    data = b"graph"
    (tmp_path / "model.onnx").write_bytes(data)
    graph = _Graph()
    monkeypatch.setattr(partition, "_DIGEST", sha256(data).hexdigest())
    monkeypatch.setattr(partition, "_BYTES", len(data))

    def session(path: Path, *, device: str) -> _Graph:
        assert path == tmp_path / "model.onnx" and device == "cpu"
        return graph

    monkeypatch.setattr(partition, "create_session", session)
    plan = Plan.model_validate(
        {
            "features": ["x"],
            "forecast": {"tick": "t", "step": 1, "horizon": 4},
            "axes": [{"field": "region", "kind": "category"}],
            "version": "2.5.0",
        }
    )
    rows = Snapshot.model_validate(
        [
            {"x": 4, "region": "a", "t": 0},
            *[{"x": i, "t": i, "region": "a"} for i in reversed(range(32))],
        ]
    )
    model = PartitionTimesFM()
    model.load(str(tmp_path))
    result = execute(model, plan, rows)
    assert result.aggregate["rearranged_horizons"] == 4
    forecast = result.aggregate["forecast"]
    assert isinstance(forecast, Forecast)
    assert forecast.ticks == (32, 33, 34, 35)
    assert forecast.quantiles[0].values == (0.0,) * 4
    assert forecast.quantiles[-1].values == (8.0,) * 4
    for shape, leads in [((1, 35), 128), ((2, 31), 128), ((2, 35), 2)]:
        graph.shape, graph.leads = shape, leads
        with pytest.raises(ValueError, match="TimesFM"):
            execute(model, plan, rows)
    model.cleanup()
    with pytest.raises(ModelLoadError, match="not loaded"):
        execute(model, plan, rows)


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__]))
