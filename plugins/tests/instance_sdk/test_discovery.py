"""Only detector evidence from the approved projection reaches a plugin."""

import pytest
from galadril_plugin_sdk.discovery import discovery_signals


def test_plugin_filters_active_without_conflating_semantics() -> None:
    first: dict[str, object] = {
        "key": "a" * 32,
        "node": "b" * 32,
        "kind": "test",
        "phenomenon": "difference",
        "value": 0.3,
        "threshold": 0.05,
        "active": True,
        "p_value": 0.01,
        "adjusted_p": 0.02,
        "probability": None,
        "evidence": {"support": 23},
    }
    second = {**first, "key": "c" * 32, "node": "d" * 32, "active": False}
    scope = {
        "series": "measure",
        "method": "rank",
        "evaluation": "holdout",
        "assumptions": "independent samples",
        "alpha": 0.05,
        "family_size": 2,
        "truncated": False,
        "findings": [first, second],
    }
    (signal,) = discovery_signals(scope)
    assert signal.key == "a" * 32 and signal.adjusted_p == 0.02
    assert len(discovery_signals(scope, active_only=False)) == 2
    for changes in (
        {"probability": 0.7},
        {"adjusted_p": 0.01},
        {"kind": "causal"},
        {"active": 1},
        {"evidence": {"support": float("inf")}},
        {"p_value": 0.4, "adjusted_p": 0.8},
    ):
        with pytest.raises(ValueError):
            discovery_signals({**scope, "findings": [{**first, **changes}]})
    with pytest.raises(ValueError):
        discovery_signals({**scope, "findings": [first, first]})
    with pytest.raises(ValueError):
        discovery_signals({"payload": scope})
