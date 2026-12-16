"""Check the documented 1898 Nile regime change using measured annual volumes."""

from hashlib import sha256

import httpx
import pytest
from galadril_inference.models.discovery import DistributionShift
from galadril_inference.partition.contracts import Plan, Snapshot
from galadril_inference.partition.execution import execute

_SOURCE = "https://raw.githubusercontent.com/statsmodels/statsmodels/v0.14.4/statsmodels/datasets/nile/nile.csv"
_SHA256 = "88e97bea7249e5832a85e41aec6ce4b8f7b1b14aae930c8363da7f193286b598"


def test_known_nile_shift() -> None:
    content = httpx.get(_SOURCE, timeout=30).raise_for_status().content
    assert sha256(content).hexdigest() == _SHA256
    rows = Snapshot.model_validate(
        [
            {
                "volume": float(volume),
                "period": "before" if int(year) < 1899 else "after",
            }
            for year, volume in (
                line.split(",") for line in content.decode().splitlines()[1:]
            )
        ]
    )
    assert len(rows.root) == 100
    plan = Plan.model_validate(
        {
            "features": ["volume"],
            "version": "1.0.0",
            "axes": [{"kind": "category", "field": "period"}],
            "discovery": {"series": "nile", "max_depth": 1, "max_axes": 1},
        }
    )
    report = execute(DistributionShift(), plan, rows)
    assert report.discovery is not None
    findings = report.discovery.findings
    assert len(findings) == 2
    for result in findings:
        print("Nile", result.value, result.evidence)
        assert result.value > 0.5
        assert {result.evidence["n"], result.evidence["m"]} == {28, 72}


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-s"]))
