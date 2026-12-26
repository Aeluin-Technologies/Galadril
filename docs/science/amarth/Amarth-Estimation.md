# Amarth estimation, policy evaluation and experimental proposals

This profile consumes the [study](Amarth-Causal-Theory.md) and a verified
[functional or bound](Amarth-Identification.md). It specifies prospective
acceptance criteria. Existing [structural](../../../platform/amarth/src/amarth/structural.py)
and [heterogeneous](../../../platform/amarth/src/amarth/estimation/heterogeneous.py)
adapters remain versioned baselines.

## Preconditions and output

1. Bind the exact estimand, population, assumptions, law leaves, graph
   revision and support witness to the estimator. Reject graph repair,
   inferred replacements for verified covariates, arbitrary complete-case
   deletion and changed scales. Preserve an identified functional even
   when a sample cannot support a numerical estimate.
2. Freeze eligibility, independent sampling and assignment units, related
   groups, folds, evaluation environments, time origins and budgets before
   fitting. Separate discovery, nuisance learning, calibration, policy
   selection and confirmation as required by the design. Keep all records
   of dependent units together. Under uncertain linkage use a conservative
   grouping valid across admitted draws or refuse the split. Fit encoding,
   imputation, projections, tuning and propensity calibration within
   training folds. No hidden or future data may influence those fits.
3. Check support by action and stratum, design rank, residual variation,
   propensity tails, largest weight, independent clusters and effective
   sample size \((\sum w)^2/\sum w^2\) by arm. For W uniform on −1,0,1
   and A=W², intercept, W and A have full rank but each stratum lacks one
   arm. Reject extrapolation. Trimming defines a new population. Clipping
   introduces possible bias and requires a separate protocol.
4. Return estimate and units, standard error when justified, uncertainty
   kind, level and scope, dependence design, multiplicity, fit diagnostics,
   assumptions, manifests, seeds and approximation errors. Distinguish
   heterogeneity across predicted contrasts from standard error. Keep
   confidence intervals, Bayesian credible intervals, prediction intervals,
   identification sets, sensitivity ranges and Monte Carlo error separate.
   Reject nonfinite or reversed endpoints and numerical effects on
   abstention.

## Static contrasts

For randomized strata use known allocation and prespecified target
weights. Compare arm means within strata and sum weighted differences.
For independent strata with fixed weights, sum squared weights times
design-based stratum variance estimates. Record assignment separate from
receipt and default to intention-to-treat. Realized study composition
and an external target can imply different effects.

For an observed W-adjustment functional with binary A, independent draws
from the target and adequate overlap, define
\(e=P(A=1\mid W)\) and \(m_a=E[Y\mid A=a,W]\).
Use out-of-fold predictions in the augmented score

$$
\Gamma=\hat m_1-\hat m_0+
  A(Y-\hat m_1)/\hat e-(1-A)(Y-\hat m_0)/(1-\hat e).
$$

Estimate ATE by its mean. Conditional on the training sample and W,
subtracting the true conditional contrast from the expected score gives

$$
(\hat e-e)\left[
 (\hat m_1-m_1)/\hat e+(\hat m_0-m_0)/(1-\hat e)
\right].
$$

This follows by replacing A and the two arm residual contributions by
their conditional expectations. Either correct nuisance component removes
this bias. For the usual root-n limit additionally require fixed folds,
bounded overlap including predictions, adequate moments, consistent
nuisances and product of L² errors \(o_p(n^{-1/2})\), with nondegenerate
variance. Under those conditions use sample SD of scores divided by
√n for an asymptotic standard error. See
[Chernozhukov et al.](https://arxiv.org/abs/1608.00060). Use known
propensities when randomized. Clustered designs need correctly weighted
cluster influence sums and a justified independent-cluster limit or
design-based inference. A time gap alone cannot justify independent rows.

For fixed baseline groups X contained in W, average scores within each
supported group for CATE, accounting for effective size and simultaneous
comparisons. ATT instead averages the conditional contrast over treated
W and requires its own estimator. A residual regression of Y−E[Y given W]
on A−e with a constant slope targets

$$
\frac{E[e(1-e)(m_1-m_0)]}{E[e(1-e)]}.
$$

Within W the covariance is e(1−e) times the conditional contrast. In
equally frequent strata with effects 0 and 4 and propensities .5 and .1,
the slope is 18/17 while ATE is 2. Require an exact linear working model
or label the weighted projection. For continuous doses require local
density support and dose-response assumptions before multiplying a slope
by a dose increment.

For nonlinear heterogeneity compare honest subsampled
[causal forests](https://arxiv.org/abs/1510.04342) with a learner of
out-of-fold scores on X. Fix subsampling, leaf variation, feature scope,
honesty partitions, tree count, inference assumptions and thread budget.
Pointwise uncertainty does not cover an adaptively chosen best subgroup.
With randomized treatment and standard normal X, use truth X²−1 to
expose a zero linear slope despite heterogeneity. Assess frozen groups
on fresh scores for calibration intercept, slope and ranking. Doubling
all predictions preserves ordering while breaking calibration.

For a verified front-door or mediation functional fit the actual arm,
mediator and outcome kernels, integrate in certificate order and account
for joint nuisance uncertainty. Linear path products require the specified
additive equations and no omitted interactions. Preserve the
[existing mediation coverage benchmark](../../src/studio/causal-investigations.md)
including the reported 119/128 and 112/128 at nominal 95%. Those counts
cannot qualify a new interval. Use paired resamples or joint influence
functions for shared data. Disjoint marginal intervals alone cannot
refute a graph. Report refit magnitude, uncertainty and status including
failed, skipped and inconclusive. A non-null refit is insufficient.

For interval identification report plug-in endpoints and separate
simultaneous sampling limits. For example, valid one-sided lower and
upper endpoint limits each at error α/2 cover the population interval
with probability at least 1−α by a union bound. Nonsmooth extrema
require appropriate inference. For sensitivity to confounding define
\(\delta_a(w)=E[Y(a)\mid A=1,w]-E[Y(a)\mid A=0,w]\).
Under consistency with overlap, replace the observed conditional contrast
by \(m_1-m_0-(1-e)\delta_1-e\delta_0\) by total expectation. Vary
prespecified feasible ranges, respecting outcome bounds. Show the region
where conclusions reverse and request independent baseline measurements.
A fitted residual does not determine the sensitivity parameters.

For compatible conditional posterior means μᵢ and variances vᵢ across
coherent linkage draws of weights wᵢ summing to one, use
\(\mu=\sum_i w_i\mu_i\) and
\(\sum_i w_i[v_i+(\mu_i-\mu)^2]\) by total variance. Do not recast
this as a frequentist confidence procedure. Retain unsupported mass,
report bounds where available and suppress pooled point estimates if a
positive-weight branch is incompatible or unresolved. Keep the upstream
cut frozen under the [shared contract](../Contracts.md).

## Dynamic policies, prediction and transport

For pre-action history Hₜ, allowed policy πₜ and terminal outcome Y,
require sequential exchangeability, consistency, explicit interference
assumptions, action support on every reachable history, observation
support and justified censoring recovery. With complete follow-up let
\(V_{T+1}=Y\). Iterate backward

$$
Q_t(h,a)=E[V_{t+1}\mid H_t=h,A_t=a],\qquad
V_t(h)=\sum_a\pi_t(a\mid h)Q_t(h,a).
$$

Average V₁ over target histories. Each step integrates the next history
under the selected action by exchangeability and consistency. For stage
rewards include the specified discount and avoid double counting terminal
reward. Compare sequential regression with logged behavior weighting
using cumulative π/g ratios for behavior g. Report per-horizon support
and ESS. Weight variance may explode. Re-evaluate the frozen policy on
fresh trajectories. Optimization with ties can invalidate regular inference.
See [Murphy](https://doi.org/10.1111/1467-9868.00389).

Test randomized A₀, L₁=A₀ plus independent standard normal noise,
A₁ randomized given L₁ with both arms possible, Y=L₁+A₁ plus independent
centered noise. At fixed A₁ the A₀ total contrast is 1. Controlling for
L₁ in a single regression gives a zero direct coefficient. With the
second action triggered by positive L₁, the contrast is
\(1+\Phi(1)-1/2\). Require evolving history in simulation. Observational
forecasts use rolling origins, purged overlapping labels and past-only
features. Score horizon-specific loss and predictive coverage. Reserve
intervention scoring for known simulator truth or qualifying experiments.

For [transport](https://arxiv.org/abs/1503.01603) from a randomized source
with covered target strata and invariant conditional contrast, average
source contrasts over target modifiers. Account for both samples. Arm
means require stronger invariance. Effects −2,+2 with second-stratum
prevalence .2 then .8 change the mean from −1.2 to +1.2. If target
mass q lacks support and outcomes have range R, use
\((1-q)\tau_{\mathrm{covered}}\pm qR\) as outer limits, using ±R if
none is covered. Mechanism change can invalidate reweighting even with
perfect overlap. Seek a target bridge study.

## Proposals and validation

Filter permissions, manipulability, harm limits, cost, carryover and
exposure constraints before generating designs. Include observation and
no action. A proposal grants no execution authority. Freeze allocation,
versions, eligibility, timing, outcome windows, stopping, power and
assignment keys. Compare blocked randomization, cluster allocation for
spillovers and sequential randomization with logged probabilities for
response-dependent treatment. For equal independent arms with common
variance σ², approximate per-arm size for a two-sided contrast Δ by
\(2\sigma^2(z_{1-\alpha/2}+z_{1-\beta})^2/\Delta^2\). Simulate power
under actual attrition, clustering and multiplicity. In a ±1 factorial
fraction C=AB, the C main effect aliases the AB interaction. Require
rank checks or add the opposite fraction. Adaptive assignments require
predictable logged probabilities, support, delayed-outcome handling and
valid sequential inference. Never reroll an ambiguous delivery.

Rank designs by a declared objective. With a justified finite predictive
model use expected entropy reduction for a discrete target or expected
reduction in optimized loss net of cost. Otherwise compare worst-case
remaining set width or pairwise distinguishability at fixed power.
For competing standard Gaussian forward and reverse models of correlation
r, setting X=1 yields Y means r versus zero. At r=0 this probe cannot
discriminate. Report ties, uncertainty, costs and scope of unsuccessful
search. Require robust dominance across a set or specify the decision
criterion. Keep proposals simulation-only pending separate effect review.

Compare matched folds and nuisance predictions against
[DoubleML](https://docs.doubleml.org/dev/guide/scores.html), and eligible
forest targets against [GRF](https://grf-labs.github.io/grf/reference/causal_forest.html)
and EconML. Keep private truth and unchosen outcomes outside workers.
Measure bias, RMSE, interval coverage and width, calibration, selective
risk, policy value and regret on held-out units, environments and periods.
Record every refusal. Repeat under linkage changes, outliers, overlap
loss and selection. Revoke a training input during fitting and require
no stale publication. Verify correction of a training row invalidates
dependent fold predictions, calibration and policy selection.

With K balanced folds and R repetitions budget RK fits per nuisance on
about n(1−1/K) rows plus O(Rn) scalar scoring. B balanced trees of
subsample s use O(Bs) nodes and O(B log s) traversal per prediction.
Sequential regression needs T dependent rounds. Explicit action paths
can scale as the number of actions raised to T. For D designs, H competing
models and J draws per model, naive mixture scoring costs O(DJH²)
likelihood calls. Bound workers, memory and cancellation latency. Measure
cold and warm latency, CPU, peak memory, throughput, contention, replay
and verification cost before distributing independent replications.
