"""Reviewed CausalRivers entry points loaded from exact source bytes."""

from contextlib import redirect_stdout
from hashlib import sha256
from importlib import import_module
from importlib.util import module_from_spec, spec_from_file_location
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from types import ModuleType, SimpleNamespace
from typing import Protocol, runtime_checkable

import numpy as np
from pydantic import FiniteFloat, TypeAdapter

from science.files import regular_reader
from science.river_eval.inputs import Batch, Matrix, Series

_PINS = {
    "tools/scoring_tools.py": "695df9e907d21ae9fae71740ef093af855c1be7d7fcda10b176d044a91e9d93c",
    "tools/baseline_methods.py": "e8ead6f1679ad39eb98f67ea04a83765b47ce2d7a8b9b689851407a35487f831",
    "tools/tools.py": "b194f3b7b983a9c0c8f3430042de41c9999429f284215665e6854c367eba7af6",
    "config/benchmark.yaml": "fa023693789c86a6e55df17542e73f0fb95fb9045ea7bd0e849ba3bbd5bde7e1",
    "config/data_preprocess/default_preprocessing.yaml": "f95812fdc571e1ca60e88851095a2094eb0ba5e568bb5878e9c85fff5fba0997",
    "config/method/var.yaml": "b3a681950c739f8f07c77ccbbbd26733b9dd518a7d616ff3b72d75d6b05c3e80",
}


def _verified(root: Path, key: str) -> bytes:
    digest = _PINS[key]
    root = root.absolute()
    with regular_reader(root / key, root=root) as stream:
        raw = stream.read(65537)
    if len(raw) > 65536 or sha256(raw).hexdigest() != digest:
        raise ValueError("Unexpected CausalRivers revision")
    return raw


def _module(root: Path, key: str) -> ModuleType:
    raw = _verified(root, key)
    _verified(root, "config/benchmark.yaml")
    with TemporaryDirectory() as work:
        path = Path(work) / "reviewed.py"
        path.write_bytes(raw)
        spec = spec_from_file_location("reviewed", path)
        if spec is None or spec.loader is None:
            raise RuntimeError("Missing Python source loader")
        module = module_from_spec(spec)
        spec.loader.exec_module(module)
        return module


class _Array(Protocol):
    def tolist(self) -> object: ...


class _Frame(Protocol):
    @property
    def values(self) -> _Array: ...
    @property
    def index(self) -> _Array: ...
    def to_dict(self) -> object: ...


@runtime_checkable
class _Pandas(Protocol):
    def DataFrame(self, data: object, *, index: object) -> _Frame: ...


@runtime_checkable
class _Tools(Protocol):
    def standard_preprocessing(
        self, data: _Frame, cfg: SimpleNamespace
    ) -> _Frame: ...
    def remove_trailing_nans(self, sample: _Frame) -> _Frame: ...


@runtime_checkable
class _Baseline(Protocol):
    def var_baseline(self, data: _Frame, cfg: SimpleNamespace) -> _Array: ...


@runtime_checkable
class _Scorer(Protocol):
    def score(self, preds: list[Matrix], labs: object) -> _Frame: ...


def _frame(root: Path, series: Series) -> _Frame:
    _verified(root, "config/data_preprocess/default_preprocessing.yaml")
    tools = _module(root, "tools/tools.py")
    pd = import_module("pandas")
    if not isinstance(tools, _Tools) or not isinstance(pd, _Pandas):
        raise RuntimeError("Unavailable reference preprocessing")
    data = pd.DataFrame(series.values, index=series.timestamps)
    cfg = SimpleNamespace(
        resolution="6h",
        interpolate=True,
        subset_month=False,
        subset_year=False,
        subsample=1,
        normalize=True,
        remove_trailing_nans_early=False,
    )
    return tools.remove_trailing_nans(tools.standard_preprocessing(data, cfg))


def _regular(frame: _Frame) -> Series:
    from datetime import datetime

    times = TypeAdapter(list[datetime]).validate_python(
        frame.index.tolist(), strict=True
    )
    values = TypeAdapter(Matrix).validate_python(frame.values.tolist())
    return Series(timestamps=tuple(t.isoformat() for t in times), values=values)


def preprocess(root: Path, series: Series) -> Series:
    """Apply upstream discovery preprocessing to one isolated window."""
    return _regular(_frame(root, series))


def var(root: Path, series: Series) -> Matrix:
    """Return absolute maximum VAR(3) coefficients in official orientation."""
    frame = _frame(root, series)
    ready = _regular(frame)
    if len(ready.values) <= 3 * len(ready.values[0]) + 4:
        raise ValueError("Insufficient data for VAR fit")
    _verified(root, "config/method/var.yaml")
    method = _module(root, "tools/baseline_methods.py")
    if not isinstance(method, _Baseline):
        raise RuntimeError("Unavailable VAR")
    cfg = SimpleNamespace(
        max_lag=3, var_absolute_values=True, map_to_summary_graph="max"
    )
    with redirect_stdout(StringIO()) as output:
        result = method.var_baseline(frame, cfg)
    if "Fitting failed" in output.getvalue():
        raise ValueError("Upstream VAR fit failed")
    return TypeAdapter(Matrix).validate_python(result.tolist())


def score(root: Path, batch: Batch) -> dict[str, float]:
    """Run the official joint and per-sample scorer after diagonal removal."""
    with np.errstate(), redirect_stdout(StringIO()):
        method = _module(root, "tools/scoring_tools.py")
        if not isinstance(method, _Scorer):
            raise RuntimeError("Unavailable scorer")
        result = method.score(list(batch.predictions), list(batch.labels))
    return TypeAdapter(dict[str, dict[str, FiniteFloat]]).validate_python(
        result.to_dict(), strict=True
    )["Result"]


def source_pins() -> dict[str, str]:
    """Return a detached copy of the exact reviewed upstream source inventory."""
    return _PINS.copy()
