"""Tests for production Tigramite temporal causal discovery."""

from importlib.metadata import version
from unittest.mock import patch

import numpy as np
import pandas as pd
import pytest
from amarth.discovery.pcmci import PcmciDiscoverer
from tigramite import data_processing as pp
from tigramite.independence_tests.parcorr import ParCorr
from tigramite.pcmci import PCMCI


def test_pcmci_reports_direction_confidence_and_lag() -> None:
    """Finds a stable delayed dependency with FDR-corrected confidence."""
    generator = np.random.default_rng(42)
    samples = 600
    cause = generator.normal(size=samples)
    effect = generator.normal(scale=0.05, size=samples)
    effect[3:] += 0.95 * cause[:-3]
    frame = pd.DataFrame(
        {"FacialExpressionShift": cause, "TextSentimentChange": effect}
    )

    graph = PcmciDiscoverer(
        tau_max=6,
        pc_alpha=0.1,
        mci_alpha=0.05,
        min_effect_size=0.1,
    ).fit(frame)

    assert graph.has_edge("FacialExpressionShift", "TextSentimentChange")
    edge = graph.edges["FacialExpressionShift", "TextSentimentChange"]
    assert edge["optimal_lag"] == 3
    assert 0.0 <= edge["confidence_score"] <= 1.0
    assert edge["confidence_score"] > 0.9
    assert edge["method"] == "tigramite.pcmci"
    assert edge["q_value"] <= 0.05


def test_pcmci_rejects_invalid_lag_and_short_or_univariate_data() -> None:
    """Returns empty graphs when temporal inference is statistically impossible."""
    with pytest.raises(ValueError, match="tau_max must be positive"):
        PcmciDiscoverer(tau_max=0)
    with pytest.raises(ValueError, match="max_conditioning_dimension"):
        PcmciDiscoverer(max_conditioning_dimension=0)

    short = pd.DataFrame({"x": [1.0, 2.0], "y": [2.0, 3.0]})
    univariate = pd.DataFrame({"x": np.arange(20, dtype=float)})
    assert PcmciDiscoverer(tau_max=1).fit(short).number_of_edges() == 0
    assert PcmciDiscoverer(tau_max=1).fit(univariate).number_of_edges() == 0


def test_locked_pcmci_retains_raw_p_and_matches_native_adjustment() -> None:
    """Compare one selected lag with both native Tigramite return modes."""
    assert version("tigramite") == "5.2.10.1"
    rng = np.random.default_rng(42)
    values = rng.normal(size=(80, 2))
    values[1:, 1] += 0.7 * values[:-1, 0]
    frame = pd.DataFrame(values, columns=["x", "y"])
    reference = PCMCI(
        dataframe=pp.DataFrame(values, var_names=["x", "y"]),
        cond_ind_test=ParCorr(significance="analytic"),
        verbosity=0,
    )
    raw = reference.run_pcmci(
        tau_min=1,
        tau_max=2,
        pc_alpha=0.2,
        alpha_level=0.05,
        max_conds_dim=5,
        fdr_method="none",
    )
    adjusted = reference.run_pcmci(
        tau_min=1,
        tau_max=2,
        pc_alpha=0.2,
        alpha_level=0.05,
        max_conds_dim=5,
        fdr_method="fdr_bh",
    )
    p = raw["p_matrix"].item(0, 1, 1)
    q = adjusted["p_matrix"].item(0, 1, 1)
    assert 0 < p < q <= 0.05

    edge = PcmciDiscoverer(tau_max=2).fit(frame).edges["x", "y"]
    assert edge["optimal_lag"] == 1
    assert edge["p_value"] == pytest.approx(p, abs=0)
    assert edge["q_value"] == pytest.approx(q, abs=0)
    assert edge["confidence_score"] == pytest.approx(1.0 - q)
    assert edge["effect_size"] == pytest.approx(
        adjusted["val_matrix"].item(0, 1, 1)
    )


def test_adjusted_tie_selects_effect_and_its_own_raw_p() -> None:
    """Include self-history in BH even though only cross-series edges survive."""
    frame = pd.DataFrame({"x": range(16), "y": range(16)})
    raw = np.ones((2, 2, 3))
    raw[0, 1, 1:] = (0.01, 0.011)
    raw[1, 0, 1] = 0.035
    statistics = np.zeros_like(raw)
    statistics[0, 1, 1:] = (0.2, -0.8)
    statistics[1, 0, 1] = 0.9
    with patch.object(
        PCMCI,
        "run_pcmci",
        return_value={"p_matrix": raw, "val_matrix": statistics},
    ) as fit:
        graph = PcmciDiscoverer(tau_max=2).fit(frame)
    fit.assert_called_once()
    assert fit.call_args.kwargs["fdr_method"] == "none"
    assert list(graph.edges) == [("x", "y")]
    edge = graph.edges["x", "y"]
    assert edge["optimal_lag"] == 2
    assert edge["effect_size"] == -0.8
    assert edge["p_value"] == 0.011
    assert edge["q_value"] == pytest.approx(0.044)


@pytest.mark.parametrize("invalid", [float("nan"), 1.2, -1.2])
def test_bad_positive_lag_parcorr_rejects_the_entire_family(
    invalid: float,
) -> None:
    """Invalid correlations must fail even for an unselected lag."""
    frame = pd.DataFrame({"x": range(16), "y": range(16)})
    statistics = np.zeros((2, 2, 2))
    statistics[0, 1, 1] = invalid
    with (
        patch.object(
            PCMCI,
            "run_pcmci",
            return_value={
                "p_matrix": np.ones_like(statistics),
                "val_matrix": statistics,
            },
        ),
        pytest.raises(ValueError, match="PCMCI"),
    ):
        PcmciDiscoverer(tau_max=1).fit(frame)


def test_parcorr_accepts_both_endpoints_and_ignores_lag_zero() -> None:
    """Restrict validation to the family tested by the adapter."""
    frame = pd.DataFrame({"x": range(16), "y": range(16)})
    statistics = np.zeros((2, 2, 2))
    statistics[:, :, 0] = np.nan
    statistics[0, 1, 1] = -1.0
    statistics[1, 0, 1] = 1.0
    with patch.object(
        PCMCI,
        "run_pcmci",
        return_value={
            "p_matrix": np.zeros_like(statistics),
            "val_matrix": statistics,
        },
    ):
        graph = PcmciDiscoverer(tau_max=1).fit(frame)
    assert graph.edges["x", "y"]["effect_size"] == -1.0
    assert graph.edges["y", "x"]["effect_size"] == 1.0


@pytest.mark.parametrize("invalid", [float("nan"), float("inf"), -0.1, 1.1])
def test_bad_positive_lag_probability_rejects_the_entire_family(
    invalid: float,
) -> None:
    """A malformed self-history would also invalidate adjusted cross-links."""
    raw = np.ones((2, 2, 2))
    raw[0, 0, 1] = invalid
    frame = pd.DataFrame({"x": range(16), "y": range(16)})
    with (
        patch.object(
            PCMCI,
            "run_pcmci",
            return_value={"p_matrix": raw, "val_matrix": np.zeros_like(raw)},
        ),
        pytest.raises(ValueError, match="PCMCI"),
    ):
        PcmciDiscoverer(tau_max=1).fit(frame)


@pytest.mark.parametrize(
    "adjusted",
    [
        None,
        np.zeros((2, 2, 1)),
        np.full((2, 2, 2), np.nan),
        np.zeros((2, 2, 2)),
    ],
)
def test_bad_adjustment_does_not_fall_back_to_raw_p(adjusted: object) -> None:
    """Missing, misaligned or impossible corrections cannot drive selection."""
    frame = pd.DataFrame({"x": range(16), "y": range(16)})
    raw = np.full((2, 2, 2), 0.01)
    with (
        patch.object(
            PCMCI,
            "run_pcmci",
            return_value={"p_matrix": raw, "val_matrix": np.ones_like(raw)},
        ),
        patch.object(PCMCI, "get_corrected_pvalues", return_value=adjusted),
        pytest.raises(ValueError, match="PCMCI"),
    ):
        PcmciDiscoverer(tau_max=1).fit(frame)


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "--import-mode=importlib"]))
