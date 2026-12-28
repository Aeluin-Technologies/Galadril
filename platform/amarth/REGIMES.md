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

## Testing whether a change is needed

The independent [screen_break](src/amarth/discovery/breaks.py) diagnostic
asks if a *constant conditional distribution* is compatible with a fixed
record. A sign reversal can leave the graph unchanged. Run this private
profile by prior design, never as a data-dependent fallback after RPCMCI.
The two procedures answer different questions. Neither selects a causal DAG.

Declare a regular, complete, bivariate Gaussian VAR(1) with intercept,
256–512 ticks, fixed units and a fixed horizon. Innovations are independent
over time, with an unknown positive definite covariance that may couple
both series. Allow zero or one exogenous break in coefficients, intercept
or covariance. For a break, require at least 32 transitions per segment.
The first changed response still uses the previous observation as its lag.
The null concerns one transition law throughout. No assumption about the
marginal distribution of the initial state is needed.

* A rejection warrants reassessing reuse of the historical model.
  It cannot distinguish an intervention from measurement drift, altered
  noise, a changing predictor slope or model misspecification.
* A retained constant model leaves the question open. A peak date alone
  cannot establish a change. Retain the complete set of plausible dates,
  which can be disjoint or span the full search.
* The guarantee applies to one predeclared horizon. Rolling reuse, choosing
  pairs after inspection, endogenous timing, an out-of-range break or
  multiple changes require separate analysis. Numerical or design refusal
  gives no conclusion. Never retry until a rejection appears.

### Likelihood and uncertainty

Following the density-ratio argument of [Wasserman, Ramdas and
Balakrishnan](https://arxiv.org/abs/1912.11436), condition on the initial
observation. Give each allowed date equal mass. For each of its two
segments use an independent proper inverse-Wishart prior with scale I₂
and 3 degrees of freedom for the innovation covariance. Given this
covariance, each of the three coefficient rows has an independent
zero-mean bivariate Gaussian prior with that covariance. The fixed prior
makes power sensitive to measurement units. The [single-change
likelihood approach](https://www.lancs.ac.uk/~eckley/papers/EckleyFearnheadKillick2010.pdf)
motivates retaining every candidate date.

For m transitions let X contain an intercept and both lagged values, and
Y both responses. Integrating out coefficients and covariance gives
the segment density below. The bivariate gamma ratio simplifies by
duplication. The second determinant uses the Schur complement of A.

    A = I₃ + XᵀX
    B = I₂ + YᵀY − YᵀX A⁻¹ XᵀY
    q = Γ(m+2) / ((2π)^m det(A) det(B)^((m+3)/2))

Let Q be the mean of the products of the two segment densities over
dates. Use E(H) = Q / sup p(H), where the denominator maximizes the full
conditional Gaussian likelihood under H. H is either constancy or a
specified break date with separate parameters on both sides. The likelihood
uses the unrestricted residual covariance divided by the number of
transitions. For any true density p in H, E(H) ≤ Q/p and Q integrates to
one. Markov's inequality bounds the probability of E(H) ≥ 20 by 5%.
Thus keeping all models with log E(H) below log 20 covers a true model
with probability at least 95% in exact arithmetic. This is unconditional
over alerts, with no promise of simultaneous retention of every equally
valid description. The bound also requires that refusal is counted as
no rejection. The largest split density is descriptive and never replaces
the mixture in this test.

Each row contributes a 5 × 5 outer product. Prefix and suffix sums and
fixed-size Cholesky decompositions give linear time and memory. Reject
if any segment Gram matrix has minimum eigenvalue at most 10⁻⁸ times its
maximum, or a decomposition or finite score fails. A separate [oracle](tests/test_regimes.py)
compares sequential bivariate Student predictive densities, direct
least-squares likelihoods and mixture normalization at both boundaries
and one interior date. These checks do not prove numerical correctness
for every admissible input.

### Synthetic regression

Use the same BuildBuddy target as RPCMCI. The test archives per-seed
diagnostics in `breaks.csv` under Bazel test outputs. The generator uses
NumPy default_rng with SeedSequence((20261228, 73, r)), r from zero.
Draw a hidden uniform integer date from 64 through 320, then 448
independent standard Gaussian innovation pairs (U, V). Start at zero,
discard 64 ticks and keep 384. For the response at tick t use

    X(t) = 0.6 X(t−1) + U(t)
    Y(t) = 0.5 Y(t−1) + b(t) X(t−1) + 0.4 U(t) + V(t)

Set b to zero for 2,000 null series. On the first 100 tapes, also switch
b from +1.5 to −1.5 and separately from +0.2 to −0.2. The screen sees
the two measurements and clock only. The test requires at most 100 null
alarms, at least 90 strong alarms and mean absolute peak error at most
five ticks among strong alarms. Record all weak outcomes. These are
synthetic regression checks. They do not establish external validity.

[BuildBuddy replay](https://app.buildbuddy.io/invocation/f68e6df5-3ff9-4f2a-9973-19ed2f3616f2)
on source tree `84653aee521806962e08b4a4346c65bc263bbcd4` took 33.0 s
for the combined test target. Intervals below are marginal, two-sided
95% exact binomial intervals for independent tapes within each row.
Comparisons between rows reuse tapes. There were no numerical refusals.

| Initial b | Alarms | Alarm rate interval | Mean retained dates of 320 | True date retained |
|---|---:|---:|---:|---:|
| 0 | 0/2,000 | 0–0.185% | 320 | No change |
| 1.5 | 100/100 | 96.37–100% | 35.46 | 100/100 |
| 0.2 | 0/100 | 0–3.63% | 320 | 100/100 |

Mean absolute peak error was 0.62 ticks for strong alarms. The screen
missed every weak reversal. Retaining every date there provided no useful
localization. On the exposed sign fixtures the RPCMCI refusals reproduced,
while the screen flagged all three series with peaks at 192, 192 and 191
for a true date of 192. On the direction fixtures the same three peaks
accompanied the existing exact RPCMCI partitions. This adds evidence of
a distribution change on the sign fixtures without supplying lagged graphs.
