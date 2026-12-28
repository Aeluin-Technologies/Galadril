# Retrospective regime search

The [RPCMCI adapter](src/amarth/discovery/regimes.py) uses the official
Tigramite 5.2.10.1 implementation of [Saggioro et al.](https://doi.org/10.1063/5.0020538).
Only the separate Bazel regime target needs the optional OR-Tools 9.15.6755
dependency. No request path, tenant authority or ESKG publication is added.
Use approved synthetic offline data in an isolated worker. The upstream
optimizer can emit diagnostics on failed iterations.

## Profile

Declare a single complete regularly sampled bivariate series, two persistent
regimes, at most one transition, stationary mechanisms within each regime,
lag one only, linear Gaussian innovations, Markov and faithful dependence,
causal sufficiency, adequate serial tests and no selection. Both series have
their own history. No contemporaneous edges are allowed. The profile limits
input to 256–512 ticks because the pinned optimizer assembles repeated
transition constraints. Require at least 32 assigned ticks per regime.
This is a numerical floor with no statistical power guarantee.

Run ParCorr, linear prediction and GLOP. Fix the search seed at 41, two
annealing starts on one worker, ten iterations, threshold 0.05, PC alpha
0.2 and PCMCI alpha 0.01. No automatic retry, threshold adjustment or
data-dependent choice of regime count. The official solver uses continuous
weights and can return fractional assignments. Do not round them. Retain
only complete binary assignments with one switch, a successful start and
zero last update for the selected solution. The count of successful starts
includes early stops without an exception. It does not count fixed points.
A nonzero update can leave the returned graphs fitted
on the preceding assignment. Refuse missing, inconsistent or nonfinite
evidence. Each accepted frame keeps all eight lag-one cells and both
assignment vectors. The regime labels are exchangeable.

The provider uses the same series to find regimes and fit the graphs.
Its in-sample objective cannot estimate forecasting error. Raw matrix
entries do not provide post-selection significance or calibrated
probabilities. No intervention effect follows from a switch.

## Locked synthetic panel

Run `//platform/amarth/tests:test_regimes` on BuildBuddy. Compare the adapter
directly with the official provider on both observed columns. The
[fixtures](tests/test_regimes.py) generate 448 Gaussian innovations per
column, discard 64 and change mechanism after 192 retained ticks. X and Y
have autoregressive coefficients 0.6 and 0.5. X initially contributes 1.5
to next-tick Y. The second regime either changes the sign or reverses the
edge with the same positive coefficient. The protocol keeps all seeds.

| Change | Seed | Provider and admission | Wrong ticks after label alignment | Lagged TP / FP / FN |
|---|---|---|---:|---|
| Sign | 41 | Fractional weights including 0.5, regime masses 365.5 and 18.5. Abstain. | — | — |
| Sign | 42, 43 | No successful optimization. Abstain on each. | — | — |
| Direction | 41, 42, 43 | Fixed points with 2, 2 and 1 successful starts. | 0 / 1,152 | 18 / 0 / 0 |

Abstention is 3/6. The direction results condition on acceptance and cannot
be extrapolated to sign changes. The first sign-only run failed on seed 42.
The expanded panel keeps the same model parameters and includes that failure.
Use independent held-out series for generalization. No regime detector is
selected for Vision.
