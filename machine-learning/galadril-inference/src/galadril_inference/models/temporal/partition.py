"""CPU TimesFM 2.5 adapter for the partition inference SDK."""

from collections import defaultdict
from collections.abc import Callable
from hashlib import file_digest
from http.client import HTTPResponse
from itertools import pairwise
from pathlib import Path
from statistics import fmean, pstdev
from tempfile import NamedTemporaryFile
from time import monotonic
from urllib.request import urlopen

import numpy as np

from galadril_inference.common.exceptions import ModelLoadError
from galadril_inference.common.types import ModelMeta
from galadril_inference.models.runtime import (
    OnnxSession,
    create_session,
    run_tensors,
)
from galadril_inference.partition.contracts import (
    Capabilities,
    Estimate,
    Forecast,
    ForecastRequest,
    Quantile,
    Work,
)
from galadril_inference.partition.execution import PartitionModel

_NAME = f"{__name__}.PartitionTimesFM"
_REVISION = "8f5747e6dfc3256886db81fa65c62c5975b88707"
_URL = (
    "https://huggingface.co/pdufour/timesfm-2.5-200m-transformers-onnx/"
    f"resolve/{_REVISION}/onnx/model.onnx"
)
_DIGEST = "4d6b58f3d21f6ffa1171f230d0b8001028d218e9b976bd60b3d7043b4033a751"
_BYTES = 1_001_713_626


def _open_graph(
    open_url: Callable[[str, None, float], object] = urlopen,
) -> HTTPResponse:
    response = open_url(_URL, None, 60.0)
    if not isinstance(response, HTTPResponse):
        raise ModelLoadError(_NAME, "Unexpected TimesFM transport")
    return response


def _verify(path: Path) -> None:
    try:
        if path.stat().st_size == _BYTES:
            with path.open("rb") as stream:
                if file_digest(stream, "sha256").hexdigest() == _DIGEST:
                    return
    except OSError as error:
        raise ModelLoadError(
            _NAME, "Cannot read TimesFM artifact for integrity check"
        ) from error
    raise ModelLoadError(_NAME, "TimesFM artifact integrity check failed")


def _history(work: Work, request: ForecastRequest) -> tuple[int, list[float]]:
    """Reduce concurrent samples by arithmetic mean without filling gaps."""
    (feature,) = work.features
    by_tick: dict[int, list[float]] = defaultdict(list)
    for row in work.rows:
        tick, observation = row[request.tick], row[feature]
        if (
            type(tick) is not int
            or abs(tick) > 2**53
            or isinstance(observation, bool)
            or not isinstance(observation, (float, int))
            or abs(observation) > 1e18
        ):
            raise ValueError("Invalid history tick or observation")
        by_tick[tick].append(float(observation))
    ticks = sorted(by_tick)
    if len(ticks) < 32 or any(
        current - previous != request.step
        for previous, current in pairwise(ticks)
    ):
        raise ValueError(
            "TimesFM requires a regular history of at least 32 periods"
        )
    return ticks[-1], [fmean(by_tick[tick]) for tick in ticks]


def _predict(session: OnnxSession | None, work: Work) -> Estimate:
    request = work.forecast
    if request is None:
        raise ValueError("Missing TimesFM horizon")
    origin, history = _history(work, request)
    if session is None:
        raise ModelLoadError(_NAME, "TimesFM is not loaded")
    # This pinned export requires two rows and shares a positivity check
    # across them. Never let a different partition affect that check.
    values = np.asarray([history], dtype=np.float32)
    shape = session.get_inputs()[0].shape
    if not shape or len(shape) != 2 or shape[0] != 2:
        raise ValueError("Incompatible TimesFM input")
    context = shape[1]
    if isinstance(context, int):
        if not len(history) <= context <= 16384:
            raise ValueError("TimesFM history exceeds the exported context")
        values = np.pad(
            values, ((0, 0), (context - len(history), 0)), mode="edge"
        )
    _, central, distribution = run_tensors(
        session, {"past_values": np.repeat(values, 2, axis=0)}
    )
    if central.shape != (2, 128) or distribution.shape != (2, 128, 10):
        raise ValueError("Incompatible TimesFM output")
    point = tuple(
        float(v)
        for v in np.asarray(central, dtype=np.float32)[
            0, : request.horizon
        ].ravel()
    )
    # Channel zero is the auxiliary point head. Increasing rearrangement
    # preserves the nine marginal samples and reports each affected horizon.
    raw = np.asarray(distribution, dtype=np.float32)[0, : request.horizon, 1:]
    ordered = np.sort(raw, axis=1)
    crossings = sum(
        not np.array_equal(ordered[i, :], raw[i, :])
        for i in range(request.horizon)
    )
    curves = tuple(
        Quantile(
            probability=(index + 1) / 10,
            values=tuple(float(v) for v in ordered[:, index].ravel()),
        )
        for index in range(9)
    )
    forecast = Forecast(
        origin=origin, step=request.step, point=point, quantiles=curves
    )
    return Estimate(
        values={
            "forecast": forecast,
            "rearranged_horizons": float(crossings),
            "weights_sha256": _DIGEST,
        },
        heterogeneity=pstdev(history),
        uncertainty=fmean(
            upper - lower
            for lower, upper in zip(
                curves[0].values, curves[-1].values, strict=True
            )
        ),
    )


class PartitionTimesFM(PartitionModel):
    """Forecast each scope's regular sequence of means, including the root."""

    def __init__(self) -> None:
        self._session: OnnxSession | None = None

    scenario_safe = True

    def meta(self) -> ModelMeta:
        """Pin the partition implementation separately from legacy TimesFM."""
        return ModelMeta(
            _NAME, "2.5.0", tags={"sha256": _DIGEST, "revision": _REVISION}
        )

    def capabilities(self) -> Capabilities:
        """Run independently because the exported graph shares positivity across a batch."""
        return Capabilities(
            forecast=True,
            max_horizon=128,
            max_nodes=16,
            overlap=True,
            min_rows=32,
            reusable=True,
            composition="forecast_scope_tick_means",
            evaluation="rolling_origin",
            uncertainty="predictive_quantiles",
        )

    def download(self, target_path: str) -> None:
        """Stream a single immutable ONNX export and publish only verified bytes."""
        destination = Path(target_path)
        destination.mkdir(parents=True, exist_ok=True)
        deadline = monotonic() + 900
        try:
            with NamedTemporaryFile(
                dir=destination, delete_on_close=False
            ) as staged:
                with _open_graph() as response:
                    while chunk := response.read(1 << 20):
                        if (
                            staged.tell() + len(chunk) > _BYTES
                            or monotonic() > deadline
                        ):
                            raise ModelLoadError(
                                _NAME, "TimesFM download budget exhausted"
                            )
                        staged.write(chunk)
                staged.close()
                path = Path(staged.name)
                _verify(path)
                path.replace(destination / "model.onnx")
        except OSError:
            raise ModelLoadError(
                _NAME, "TimesFM download unavailable"
            ) from None

    def load(self, artifact_path: str) -> None:
        """Verify the exact graph again after any transfer from the artifact store."""
        path = Path(artifact_path) / "model.onnx"
        _verify(path)
        if self._session is None:
            self._session = create_session(path, device="cpu")

    def cleanup(self) -> None:
        """Release the worker-owned native session."""
        self._session = None

    def estimate(self, batch: tuple[Work, ...]) -> tuple[Estimate, ...]:
        """Emit points and nine marginal quantile curves for each horizon."""
        return tuple(_predict(self._session, work) for work in batch)
