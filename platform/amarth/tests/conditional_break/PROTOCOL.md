# Conditional transition screen, frozen synthetic protocol 1

Base Galadril `2133b449a6a0dc31f28e71e240b8bb6acfd9d5de`.
Keep the [original experiment](../../REGIMES.md) and its full negative
results. This new experiment is a prospective synthetic replication
within a previously exposed family. It cannot provide external evidence.
Use only the manual BuildBuddy target
`//platform/amarth/tests/conditional_break:study`, one BLAS thread, 480 s
wall budget. Preserve every run, error, abstention and warning. Publish
one row per independent series before making comparisons. No repeated
looks, alternative seeds, tuning or combining alarms across methods.

## Question

Does a prespecified directional test increase the chance of detecting a
weak change in the conditional law while keeping the per-horizon 5%
false alarm budget? Compare the existing `screen_break` and the proposed
`conditional_break` on identical measurements and assumptions. Each
uses one fixed horizon. They are alternative policies. Never take the
union of their rejections. Neither receives the regime date, equations,
simulation parameters, scenario or outcome labels.

## Null and statistic

The null is one time-homogeneous bivariate Gaussian VAR(1) with intercept,
unknown transition matrix and positive definite innovation covariance.
Innovations are independent across ticks and independent of the starting
value. Feedback and correlated innovations are allowed. Use 256–512
complete regular observations, fixed before inspection. Register the
first column X and the second Y. Either model may abstain on numerical
or design failure. Treat abstention as no alarm in the study.

Given all X and all even Y, the interior odd Y observations are independent
Gaussian with a common variance and a linear conditional mean. Each appears
only in the two adjacent transition densities. Expanding their quadratic
terms yields the same coefficient on the square of each odd Y. Its linear
term involves only an intercept, previous, current and next X and previous
and next Y. An unpaired final odd Y is ignored and integrates out. This
uses future ticks for retrospective analysis only. The neighboring Markov
structure follows the precision-matrix argument for
[Gaussian conditional independence](https://stat.ethz.ch/Teaching/kuensch/spat-stat.pdf).

Let D contain those six regressors, Z the interior odd Y vector of length m,
and H the orthogonal projector onto the complement of D. For every k from
16 through m−16 inclusive let w(k) be previous X minus current X on the
first k rows, zero elsewhere. This fixed contrast targets a changing lag
response amid persistence. Use the maximum absolute cosine

    max_k | <H Z, H w(k)> | / (||H Z|| ||H w(k)||).

Report the first odd response in the right segment at the earliest maximum.
It is a descriptive location with parity resolution, never a confidence
limit. Refuse ambiguous columns, deficient or ill-conditioned D (smallest
singular value at most 10⁻⁸ of largest), vanishing projected directions
or nonfinite scores. Refusal cannot trigger an alternative method.

Under the null the direction of H Z has the law of the direction of H G
for a standard Gaussian vector G. Nuisance means and scale cancel. Use
399 independent Gaussian vectors on exactly the same design and repeat
the full date scan on each. Following [Dufour's Monte Carlo testing
principle](https://www2.cirano.qc.ca/~dufourj/Web_Site/Coudin_Dufour_2007_ExactSignInfe_W.pdf),
compute (1 + number of simulated maxima at least as large as observed)
divided by 400. Reject at or below 0.05. Count ties against rejection.
Exchangeability bounds the probability of rejection by 20/400 in exact
arithmetic. Any extra numerical refusal can only remove an alarm. The
guarantee averages over independent simulator draws. It is not conditional
on a chosen lucky seed. The proof does not cover selected directions,
serially dependent innovations, repeated monitoring or model misspecification.

## Untouched streams

Use NumPy default_rng with SeedSequence((20261229, 901, family, i, stream)).
Index i starts at zero within each family. Stream 0 draws one integer date
uniformly from 64 through 320 inclusive. Stream 1 supplies 448 ordered pairs
(U,V) of independent standard normals. Stream 2 supplies a single nonnegative
63-bit integer for an independent default_rng calibration stream. Start
X and Y at zero, discard 64 observations and retain 384 ticks indexed from
zero. Let t be the response tick. Generate

    X(t) = 0.6 X(t−1) + a Y(t−1) + U(t)
    Y(t) = 0.5 Y(t−1) + b X(t−1) + 0.4 U(t) + s V(t)

Default a=0, b=0, s=1. The first changed response is at the hidden date.

| Family | Replicates | Change |
|---|---:|---|
| 0 | 1,000 | None |
| 1 | 1,000 | None, a=0.15 and b=0.2 throughout |
| 2 | 1,000 | b from 0.2 to −0.2 |
| 3 | 200 | b from 1.5 to −1.5 |
| 4 | 200 | s from 1 to 2 with constant b=0 |

Family 4 changes noise alone. Its alarms are distribution alarms, never
evidence of a changed lag effect. For every family 2 series also construct
a paired SCM with independent latent driver L following the same X recursion,
X an exact measurement of L, and Y responding to lagged L. Under the same
disturbances require identical observations. A one-unit intervention on the
recorded X at the preceding tick changes next Y by b in the original model
and by zero in the copy model. Verify the contrast explicitly. Reuse the
same screen result on the identical tape. Never count the copy twice.

## Decision and reporting

Require all 3,400 paired runs and no execution errors for a clean panel.
Keep abstentions in every denominator and disallow a gain claim if any
profile exceeds 1% abstention. Report the two null rates separately and
pooled with Wilson 95% intervals. Require pooled rate between 3% and 7%
and at most 100 of 2,000 alarms for the candidate. Keep the 5% theoretical
budget regardless of empirical variation. Preserve any failed gate.
For the strong control require at least 90% alarms and conditional mean
absolute location error at most five ticks for the candidate.

The sole primary contrast is the weak paired difference D in alarm
indicators, candidate minus existing. Report its mean and the one-sided
95% Hoeffding lower bound mean(D) − sqrt(2 log(20)/1000) for D in [−1,1].
Require this lower bound to exceed 0.10. Report all four paired cells,
absolute location errors conditional on alarms in changed series, null
false alarms, peak RSS, elapsed and CPU times. Inspect tied ranks and a
direct projection oracle separately. A failed gate does not authorize
a new threshold or post hoc claim. No result enables publication, causal
attribution, automated invalidation, continuous monitoring or deployment.
