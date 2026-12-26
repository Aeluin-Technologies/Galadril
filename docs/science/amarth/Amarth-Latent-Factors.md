# Amarth latent factors and changing mechanisms

This profile extends the [study contract](Amarth-Causal-Theory.md).
A residual can challenge a fitted explanation. It supplies neither a
latent variable nor an identity. Amarth may record an unresolved discrepancy
without proposing any new mechanism.

## Variables, roles and revisions

For one coherent LI-ESKG assignment Z, distinguish hidden process H,
environment C, regime R, true measurements X, inclusion D and observation
mask M. A permitted model family can specify

$$
H_{jt}=f_{j,R_t}(Pa_{jt},U_{jt}),\qquad
X_{it}=g_{i,C_t}(H_t,Pa^X_{it},V_{it}),\qquad
(D_t,M_t)\sim K_t(\cdot\mid H_t,X_t,C_t,\text{history}).
$$

Only included, unmasked readings are available. Declare initial law,
shock dependence including measurement errors, allowed lags, same-tick
order, regime transition or external schedule, sensor calibration, clock
precision and censoring. Give distinct meanings to a missing reading,
a zero and an absent unit. Partition by authorized unit, instrument,
regime and valid time before aggregating. Preserve gaps. Do not splice
two subjects into one series or use a late reading before its record cut.

Z assigns occurrences to units. H describes a process under a model.
A changed Z changes the cohort or trajectories and requires replay under
the [shared coupling contract](../Contracts.md). A model coordinate,
bidirected endpoint, unexplained association or proposed confounder
cannot create an ESKG person, modify a linkage weight or attest a new
observation. A newly measured variable needs its own sourced occurrence
and a reviewed mapping to the model. Identity ambiguity, latent causal
state, unobserved relational attribute and unknown relationship membership
have separate types.

| Query-relative role | Required distinction and useful discriminator |
| --- | --- |
| Common factor | H → X₁ and H → X₂ can explain covariance. Repeat measurements using independent instruments distinguish shared sensor errors under a calibration model. |
| Confounder | An open A ← H → Y path can bias an observational contrast. Seek a validated baseline measurement and recheck all paths, or compare with a randomized assignment. |
| Mediator | A → H → Y contributes to a total effect. Adjusting for descendants can remove part of that effect. Seek timed mediator measurements and a justified intervention. |
| Moderator | The response contrast varies by H. Require a baseline definition and support within strata. A moderator may also be a confounder. |
| Measurement | Reflective H → X differs from constructing a score from X. Changing a displayed score need not change its cause. Compare gain changes against an independent standard. |
| Regime | Changing selection, sensor calibration, shocks and response functions can each mimic a break. Hold out future blocks and compare predictions under each explanation. |

Preserve the following distinct artifacts.

1. A discrepancy records fitted null, residual definition, reference
   distribution, evaluation split, size, uncertainty, multiplicity family,
   direction, localization and sensitivity to missingness and cadence.
   A failed fit, insufficient power or unavailable test is inconclusive.
2. A candidate needs a specified mechanism, graph revision, applicable
   contrast, timing, domain, assumptions, supporting and conflicting
   observations, alternatives including a no-new-factor explanation,
   falsifiable implications and an allowed discriminating observation.
   Return these fields as the explanation. If allowed measurements cannot
   discriminate, record the equivalence and scope searched.
3. A fitted representation adds training lineage, model revision, recovery
   equivalence, anchors, diagnostics, approximation error and expiry.
   Promotion to a causal estimand requires a separate
   [identification argument](Amarth-Identification.md) invariant to every
   permitted transformation. Preserve invalidated versions and their
   refutation evidence.

## What the measurements identify

For standardized scalar H and centered indicators
\(X_i=\lambda_i H+\epsilon_i\), assume uncorrelated errors independent
of H, stable loadings and representative sampling. Off-diagonal
\(\sigma_{ij}=\lambda_i\lambda_j\). Hence for nonzero loadings

$$
\lambda_1^2=\sigma_{12}\sigma_{13}/\sigma_{23},\qquad
\sigma_{12}\sigma_{34}-\sigma_{13}\sigma_{24}=0.
$$

Three indicators determine squared loadings under these assumptions.
Require a sign convention or physical anchor, nonnegative residual
variances, informative denominators and sampling uncertainty. Four
distinct indicators give an overidentifying restriction. Duplicate
sensors and degeneracy can satisfy it. Correlated errors, selection
and multiple factors can break it. Test invariance of loadings and
intercepts across sources before comparing scores.

With isotropic Gaussian H and sensor B, replacing H by QH and B by
\(BQ^\top\) for any orthogonal Q leaves all measurements unchanged.
An intervention on coordinate one can change meaning under rotation.
Record whether recovery permits arbitrary block transformations,
componentwise invertible changes and permutations, or calibrated units
with named anchors. Test counterexamples by rotating inputs, reversing
signs and using emissions depending only on H². Reconstruction alone
does not identify coordinates. See [Locatello et al.](https://proceedings.mlr.press/v97/locatello19a.html).

For independent fair binary structural roots A and Y with no causal path
between them, inclusion only when A=Y gives perfect
association among selected records with both marginals unchanged.
The population effect is zero. Identical selected observations can arise
from a direct copy with complete inclusion. Require an inclusion diagram,
available sampling frame and target-specific recovery. Inverse inclusion
weighting requires justified exchangeability, identified probabilities
and positive support. Otherwise report selected descriptions, valid sets
or abstention. Never infer a selection mask from unauthorized data.

## Validation across environments

Fit the stationary null on training data. On independent confirmation
units compare residual means, dispersion, serial dependence and conditional
dependence on candidate omitted predictors. Use tests calibrated to the
sampling design, specify equivalence margins and power, and account for
multiple windows and targets. Compare nonlinear measured-only models,
extra lags, correlated measurement errors and altered inclusion before
attributing lack of fit to hidden dynamics. Freeze change boundaries on
training data or correct for searching them. Report detection delay,
location intervals, minimum dwell, recurrence and false alarms per unit
time. Use past-only filtering online. Smoothing with future data belongs
to retrospective analysis.

For [invariant causal prediction](https://arxiv.org/abs/1501.01332)
test a common conditional mechanism for Y across prespecified environments
for each candidate predictor set. Under the invariant true-parent null,
if the true set is tested at size at most α, its acceptance ensures
the intersection of accepted sets is contained in the true set.
Thus a false inclusion has probability at most α under those conditions.
No accepted set flags incompatibility or test failure. A nonempty family
with empty intersection supports no robust inclusion. Screening out a
parent set, intervening on Y or using independent-row tests on dependent
series removes the guarantee. Check overlap and effective independent
units. For multiple targets control the family separately.

Record whether context changes sampling, a sensor, treatment or a
mechanism. Joint causal inference requires explicit context assumptions.
Outcome-triggered referral can violate exogeneity. A common policy can
move several mechanisms together, invalidating orientation from independent
changes in [CD-NOD](https://www.jmlr.org/papers/v21/19-232.html).
Permuting arbitrary site codes must preserve results. Cross-source pairing
requires a justified alignment. A tenant boundary grants no experimental
variation.

### Experimental adapters

* [CaDRe](https://proceedings.mlr.press/v306/fu26i.html) requires matched
  temporal contexts, the proposed dynamic model, independent innovations,
  faithfulness and regular, distinguishable observation laws with injective
  contextual operators. Keep block recovery separate from stronger sparse
  graph claims with additional derivative conditions. Sample rank cannot
  prove population injectivity. Compare with dynamic factors and PCA plus
  lag search on the same held-out transitions.
* [TRACE](https://proceedings.mlr.press/v306/fan26i.html) models continuous
  mechanism evolution by simplex weights over K reference domains. Require
  the stated invertible mixing, noise and variability conditions. For a
  linearized mean contrast matrix B with k=K−1 columns in d dimensions,
  require full column rank. Perturbation by e gives coefficient error at
  most \(\|e\|/\sigma_{\min}(B)\) for unconstrained least squares by
  the pseudoinverse norm. Include approximation error. Reject collinear
  atoms, inspect residuals before projection and compare with switching
  and smooth baselines. Weights have no edge-probability interpretation.

Keep these profiles offline until pinned code, licenses, training data,
resource limits, model artifacts and independent evaluation are reviewed.
Score linear subspaces by angles, monotone components by permutation-matched
absolute rank association and calibrated trajectories by scale-aware error.
For general nonlinear blocks use invariant tasks. Keep truth and alignment
oracles with the scorer. Compare omitted confounding, pure measurement
drift, misspecification, selection and nulls for alarm precision, recall,
abstention, calibration where defined and held-out degradation.

## Costs and invalidation

For p indicators and n rows, dense covariance costs O(np²) time and
O(p²) memory, exhaustive tetrads O(p⁴) additional operations. Prespecify
panels. With predictor cap b, invariant search tests
\(\sum_{j=0}^b {p\choose j}\) sets, each dense linear fit costing
O(n(j+1)²). A cap can exclude the truth. Constant B needs O(dk²)
QR setup and O(dk+k²) per point. Charge training, tuning, held-out tests,
device memory and uncertainty replications separately.

A correction invalidates affected lag windows, fitted screens, shared
bases, calibration and subsequent claims. Refilter recurrent suffixes
and refit global smoothers unless a smaller region is justified. Withdraw
interpretations when an anchor is revoked. Compare selective and cold
replay, including changed identity draws. Bind all artifacts to permitted
training roots. A protected outlier, hidden relationship or foreign
tenant change must leave visible diagnostics and proposals unchanged.
Reauthorize at restoration and fenced release.
