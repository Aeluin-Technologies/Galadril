# Attribution of the finite LI approximation

This is a post-disclosure explanation of the [matched
loss](RESULTS.md) and [decision](DECISION_RESULTS.md) accounts.
It is frozen before computing the following sensitivities. Leave the
registered experiments, thresholds, charges, actual seeds, fits, draws,
results and activation gates unchanged. Use only the three published
archives, separately, with the original manifest SHA-256 values below.
No new independent information, outcome, draw, provider call or donor.
Do not optimize a budget or select a sampler.

| Cohort | Panels | SHA-256 |
|---|---:|---|
| Development | 100 | e3ca8abc0441b7b49ad8a183db527bdebd859c606e44990a8907b4ef9f462745 |
| Validation | 200 | 6ed8f1c2037fdd98d999bcb024236019bc6a09bbddacc3d18d57518b9c058b04 |
| Replication | 200 | e71df493c77dfda6b8d2366f905c11a91115ae357fc5e33e512bbfcba2167155 |

## Fixed inputs and hypothetical randomness

For every archived T1 request under AL, AGL, AEL, AGEL and challengeL,
use its recorded exhaustive five-state law in order 000, 001, 010, 011,
012 and all its saved worlds. Check every frequency against the sealed
packet. The exposure event is membership of the first two states.
Do not substitute the conditional summaries of the Gibbs sampler.
Hold assignments, observed responses and all comparison odds fixed.

Under an **idealized** stream of independent continuous uniforms,
a single-site Gibbs update normalizes the probabilities of states
with unchanged partition of the other two observations. One sweep
averages the six ordered products, sampling each site once. Check
stationarity. Start the first chain at 012 and the other uniformly on
001, 010, 011. Discard 32 sweeps, then count membership after each
of 64 further sweeps. Propagate the full joint law of state and count,
then convolve both count distributions. Independently check this law
and its first two moments. The actual deterministic implementation
at LI-ESKG revision 9be667c1c9b7663b34c7314ae267b2d8c70d5bf2
uses one stream per request. Neither chain independence nor uniform
independence across bookings is asserted for those recorded bits.
The 128 observations are dependent within each chain even in the
idealization. A binomial calculation is not the sampler law.

## Readout

Retain the original hard rule. A count of 64 vetoes the panel. With
no tie, an empty reconstructed group costs one. Compute these two
probabilities directly. For the other assignments use products of
per-booking probabilities. Integrate the capped squared contrast error
against the original effect and the exact signed permutation decisions
of [the frozen analysis](DECISIONS.md) on the same response vector.
This use of the empirical contrast presumes successful fits on the
hypothetical supported tables. It does not claim that they ran.
Keep a unit refusal charge and count no detection on refused panels.
For efficient summation, keep the most probable 4,096 binary assignments
per panel at most, stopping earlier if unaccounted supported mass is
at most 1e-10. Bound each omitted contribution by all remaining supported
mass. Report the bound and check totals numerically. Never renormalize
a retained subset. Keep exact tie and no-overlap masses outside this
truncation. Report Brier risk and its sampling variance term without
assignment truncation. Preserve per-panel rows and the five profiles.

Separate the observed change from exhaustive to empirical into the
idealized mean change and the realized residual. Use positive gains for
a reduction in loss or an increase in correct-direction detections.
Preserve wrong directions and sharp-null rejections. Compare the
registered seven factorial contrasts on unchanged non-L arms and
respectively exhaustive, idealized and observed L summaries. Also show
source review for each pipeline. No independence across arms is needed
for these linear differences. This is deterministic sensitivity analysis,
without new intervals, significance tests or safety claims. Neither a
favorable seed nor a favorable idealized mean establishes better causal
identification or changes the historical qualification decision.
