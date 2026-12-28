"""One fixed identity assignment per invocation, never an identity update."""

from __future__ import annotations

import re
import subprocess
import unittest
from collections.abc import Hashable
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import networkx as nx
import pandas as pd
from amarth.trials.population_effect import estimate

_ESTIMATE = "amarth.trials.population_effect.DowhyEstimator.estimate_effect"


def _invoke(raw: bytes, *args: str) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        [Path(__file__).with_name("population_effect"), *args],
        input=raw,
        capture_output=True,
        check=False,
        timeout=60,
    )


class PopulationEffectTest(unittest.TestCase):
    def test_real_dowhy_conditional_contrasts(self) -> None:
        """Both directions of the closed trial run through the real binary."""
        for assignment, numerator in ((b"linked", 1), (b"separate", -1)):
            process = _invoke(assignment + b"\n")
            self.assertEqual(process.returncode, 0, process.stderr)
            # Match the entire response, including the final LF. Duplicate
            # fields, logs and trailing messages must not reach the consumer.
            match = re.fullmatch(
                rb'{"assignment":"(linked|separate)","ate":'
                rb"(-?0\.[0-9]+(?:[eE][+-]?[0-9]+)?)}\n",
                process.stdout,
            )
            if match is None:
                self.fail(f"Invalid provider response: {process.stdout!r}")
            self.assertEqual(match.group(1), assignment)
            self.assertAlmostEqual(
                float(match.group(2)), numerator / 18, delta=1e-10
            )

    def test_closed_wire(self) -> None:
        """Do not accept implicit whitespace, extra records or user options."""
        for raw in (
            b"",
            b"linked",
            b"linked\r\n",
            b"separate\n ",
            b"separate\nlinked\n",
            b"linked\x00\n",
            b"\xff\n",
        ):
            process = _invoke(raw)
            self.assertNotEqual(process.returncode, 0)
            self.assertEqual(process.stdout, b"")
        extra = _invoke(b"linked\n", "--assignment=separate")
        self.assertNotEqual(extra.returncode, 0)
        self.assertEqual(extra.stdout, b"")

    def test_register_and_single_branch(self) -> None:
        """The seventeenth subject alone changes exposure. r1 is no subject."""

        def inspect(
            frame: pd.DataFrame,
            graph: nx.DiGraph[Hashable],
            treatment: str,
            outcome: str,
        ) -> None:
            self.assertEqual((treatment, outcome), ("exposure", "response"))
            self.assertEqual(tuple(graph.edges), ((treatment, outcome),))
            self.assertEqual(tuple(frame.columns), (treatment, outcome))
            self.assertEqual(
                tuple(frame[treatment]), (0, 0, 1, 1) * 4 + (active,)
            )
            self.assertEqual(tuple(frame[outcome]), (0, 1, 0, 1) * 4 + (1,))

        for active in (1, 0):
            with patch(_ESTIMATE, side_effect=inspect) as provider:
                with self.assertRaises(ValueError):
                    estimate("linked" if active else "separate")
            provider.assert_called_once()

    def test_reject_substitution_and_provider_drift(self) -> None:
        """A reference value cannot substitute for missing provider evidence."""
        with (
            patch(
                "amarth.trials.population_effect.version", return_value="0.13"
            ),
            self.assertRaises(ValueError),
        ):
            estimate("linked")
        for field, value in (
            ("outcome", "exposure"),
            ("treatment", "response"),
            ("method_name", "backdoor.propensity_score_matching"),
            ("adjustment", ("extra",)),
            ("adjustment", None),
            ("ate", -1 / 18),
            ("ate", 1 / 18 + 1.01e-10),
            ("ate", float("nan")),
            ("ate", float("inf")),
            ("p_value", -0.5),
        ):
            result = SimpleNamespace(
                treatment="exposure",
                outcome="response",
                method_name="backdoor.linear_regression",
                adjustment=(),
                ate=1 / 18,
                stderr=None,
                p_value=None,
            )
            setattr(result, field, value)
            with (
                patch(_ESTIMATE, return_value=result),
                self.assertRaises(ValueError),
            ):
                estimate("linked")


if __name__ == "__main__":
    unittest.main()
