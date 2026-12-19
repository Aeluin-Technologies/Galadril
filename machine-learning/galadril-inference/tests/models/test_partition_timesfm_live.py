"""Rolling-origin hindcast on measured yearly sunspot counts with actual TimesFM."""

from hashlib import sha256
from pathlib import Path
from statistics import fmean
from time import perf_counter

import httpx
import pytest
from galadril_inference.models.temporal.partition import PartitionTimesFM
from galadril_inference.partition.contracts import Forecast, Plan, Snapshot
from galadril_inference.partition.execution import Memo, execute

_SERIES = "https://raw.githubusercontent.com/statsmodels/statsmodels/v0.14.4/statsmodels/datasets/sunspots/sunspots.csv"
_DIGEST = "f67889b1d9002cd5227f0e0ef54e35b419cdd85a31279adef6f73fb41e5c0a9b"


def test_yearly_hindcast(tmp_path: Path) -> None:
    source = httpx.get(_SERIES, timeout=30).raise_for_status().content
    assert sha256(source).hexdigest() == _DIGEST
    observations = tuple(
        (int(year), float(count))
        for year, count in (
            line.split(",") for line in source.decode().splitlines()[1:]
        )
    )
    assert len(observations) == 309
    model = PartitionTimesFM()
    start = perf_counter()
    model.download(str(tmp_path))
    model.load(str(tmp_path))
    print("TimesFM 2.5.0 bootstrap_seconds", perf_counter() - start)
    plan = Plan.model_validate(
        {
            "features": ["count"],
            "forecast": {"tick": "year", "step": 1, "horizon": 8},
            "axes": [{"field": "period", "kind": "category"}],
            "version": "2.5.0",
        }
    )
    memo = Memo()
    try:
        for end in (293, 301):
            history = observations[:end]
            future = tuple(n for _, n in observations[end : end + 8])
            rows = Snapshot.model_validate(
                [
                    {
                        "period": "early" if y < 1900 else "recent",
                        "year": y,
                        "count": n,
                    }
                    for y, n in history
                ]
            )
            start = perf_counter()
            result = execute(
                model, plan, rows, memo=memo, scope="public-sunspots"
            )
            elapsed = perf_counter() - start
            assert len(result.nodes) == 3
            if end == 301:
                assert memo.hits == 1
            forecast = result.aggregate["forecast"]
            assert isinstance(forecast, Forecast)
            assert forecast.origin == history[-1][0]
            assert len(forecast.quantiles) == 9 and len(forecast.point) == 8
            assert len(set(forecast.point)) > 1
            assert forecast.quantiles[0].values != forecast.quantiles[-1].values
            print(
                "TimesFM",
                forecast.origin,
                "seconds",
                elapsed,
                "memo_hits",
                memo.hits,
                "persistence_mae",
                fmean(abs(y - history[-1][1]) for y in future),
                "point",
                forecast.point,
                "metrics",
                model.evaluate(result.nodes[0].estimate, future),
            )
    finally:
        model.cleanup()


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-s"]))
