# Does an audit justify borrowing a source preference?

Prospective, single-use paired-transcode study. This is a new target
population and a new assignment estimand. None of the earlier
[protocol](PROTOCOL.md), [replication](REPLICATION.md), thresholds,
receipts or conclusions changes. Leave the reserved donor family closed.
Do not enable any policy. The estimand is the constant effect of randomized
assignment within known pairs. Unknown interference, confounding, mechanistic
discovery, experimental noncompliance and general identification are out of
scope. No performance guarantee follows from this design.

## Why these comparisons

* [Plummer](https://www.wu.ac.at/fileadmin/wu/d/i/statmath/Research_Seminar/WS_2015-16/paperplummer.pdf)
  and [Liu and Goudie](https://arxiv.org/abs/2211.03274) motivate fixing
  a trusted marginal in a modular analysis. Cutting the response-to-link
  path preserves the declared assignment distribution while averaging the
  full response posterior conditional on each assignment.
* [Carmona and Nicholls](https://proceedings.mlr.press/v108/carmona20a.html)
  put the influence parameter inside an auxiliary likelihood integral.
  That construction retains the full likelihood for estimation conditional
  on the latent state. The study also tests the two endpoints.
* [Guha, Reiter and Mercatanti](https://arxiv.org/abs/2002.09119) and
  [Wortman and Reiter](https://arxiv.org/abs/1709.03631) connect linkage
  to causal analysis in different split-file designs. A helpful joint
  fit is possible, but allowing the same response to certify a persistent
  link and then treating that link as independent evidence is inadmissible.
  All feedback below is transient and internal to one effect evaluation.
* [Liu, Wong and Kong](https://doi.org/10.1093/biomet/81.1.27) study
  the variance consequences of conditioning within Gibbs chains.
  [The MCMC survey](https://arxiv.org/abs/2101.01011) distinguishes several
  meanings of Rao–Blackwellization. Here the conditional readout integrates
  endpoint updates. It is not the conditional expectation of the final
  capped loss. Compare its accuracy to enumeration on the same solve.
* [Robust borrowing](https://doi.org/10.1111/biom.12242) motivates limiting
  the influence of prior evidence under conflict. Here history changes
  only prior source odds. There is no claim of implementing a clinical
  meta-analytic predictive prior. The present labels let the selector
  compare competing measurement models before seeing responses.
* [Proper scoring rules](https://sites.stat.washington.edu/raftery/Research/PDF/Gneiting2007jasa.pdf)
  distinguish probabilistic accuracy from the value of a decision.
  [Selective classification](https://jmlr2020.csail.mit.edu/papers/volume11/el-yaniv10a/el-yaniv10a.pdf)
  motivates reporting what fraction of cases receive a decision
  alongside its risk. A score used to select an action does not establish
  its calibration on independent records.

## One new population

Generate exactly 4,000 independently randomized environments, with no
pilot on the new law. Five measurement profiles cross two schema layouts
and three effect levels. Per profile and layout use 100 effects of −1,
200 nulls and 100 effects of +1. Shuffle order privately across all cells.
Use independent domain-separated streams under one new private seed.
This is a fixed stress mixture. The 2,000 null and 2,000 non-null
environments support aggregate diagnostics. Each profile has 400 nulls.
No assertion of profile-level safety follows.

Each environment has twelve current confirmed audit triads and twelve
distinct trial triads with independent fair orientations. Each trial
triad represents one randomized pair of people. Z is one if the left
person was assigned treatment. Contrast D is left response minus right
response, equal to (2Z−1)τ plus independent standard normal noise. No
nuisance-response covariate or response history goes to the linker.
The index, recipient and bridge determine the three comparison edges.
The bridge is the recipient with probability one half, the index with
probability one quarter, otherwise a distinct person. Coincident roles
give true partition weights (3,1,1,2,1)/8 in order 000,001,010,011,012.
The frozen working prior remains (2,1,1,1,1)/6. This is deliberate model
misspecification. Never feed the true law into an arm.

Within each edge independently sample three latent codes per person
with alphabet sizes 8, 16 and 32. The lower half of each alphabet has
three quarters of the mass, uniform within each half. Both sources use
the same underlying edge. A fresh issue code accompanies each receipt.
GOL verifies which of the last two fields is birth. There are four lots
per environment, each contributing three audit and three test triads.
Their order is shuffled separately. Per source, lot and field draw one
fixed nonzero bit mask. The source modes are

* R retains the true receipt code, reversing its binary digits at fixed
  width independently per field with probability .04.
* D applies the lot masks by XOR on all three receipt fields together
  with probability .78 per edge, otherwise retaining them.
* C copies the intake regardless of recipient, with the same independent
  bit reversal as R. High agreement can be completely uninformative.

Past audits measure birth disagreement on 32 disjoint known matches per
source, four lots of eight, under modes RD. Use the same random permutation
of the two source names in historical and current data. Current profiles
are stable RD, stale DR, copy RC, similar RR and blind CC. Measurement
mode and treatment effect vary independently by design. Under CC the
identity evidence is unrelated to test orientation. A sign requires an
anchor even if the responses contain information on effect magnitude.
No policy receives profile, mode, stratum, trial assignment or grading
effect. No date or causal-mechanism change can be inferred from this
experiment.

## Before the trial responses

Every policy is charged the same common preparation, both sources, both
historical counts and twelve audited current labels. No extra purchase.
For each block use the existing 8,192-label development training of the
pair logistic scorer and the nine-bit histogram gradient booster. Also fit
the same booster on indices 0,1,3,4,6,7 alone, removing the birth comparison.
Use the same labels and locked scikit-learn version. Retain all artifacts
and compare to the deterministic transport-control fits before grading.
The limited comparison measures the value of using a field and refitting
with it. It cannot identify a GOL service advantage over an identical
verified flat export. Mandatory authorization and role validity are never
optional or attenuated.

Use the actual GOL role check, ESKG core historical cut with synthetic
authority and T1 LI-ESKG peer in the networkless scoring action. Verify
the role map and history against the supplied facts. Read both approved
rosters. For each triad retain the frequency among 128 worlds, the
conditional update mean and the exact sum of masses 000 and 001, all
from one transfer. Verify the raw transfer at the boundary, retain
its digest and the five source score vectors, without persisting the
full wire. Prefer the smaller historical error count, left on ties.
The old sign challenge compares 24 current triads before opening the
individual audit labels. With lot dependence and nonexchangeable
sources its nominal cutoff is a heuristic, not a significance claim.

For an expert with probability p and slope t, set f to .5 for t=0,
otherwise p^t / (p^t + (1−p)^t). Use slopes 0, .25, .5, 1, 2 with
equal prior weights when varying calibration. Tempering measurement
odds is separate from feedback in the response model. For each candidate
use the product of the twelve predictive probabilities of the correct
orientation, smoothing each value u to (.5 + 8192u) / 8193 **only** in
the audit score. This fixes a finite endpoint penalty even for a
completely wrong deterministic expert. Multiply once by prior source
weight and normalize. No label updates the model and then serves as
a second independent vote. Use prior source odds 4 to 1 favoring
the historical choice when borrowing, 1 to 1 on ties or without memory.
This modest preference is a fixed policy choice, not a learned truth.
All model priors within a source are equal. Export the weighted mean f
on each of the twelve different trial positions. Record source, feature,
LI and neutral-component weights without interpreting them as calibrated
probabilities of model correctness.

| Policy | Frozen assignment input |
|---|---|
| first | Nine-bit booster on the first physical source |
| limited | Six-bit booster on historical source |
| history | Nine-bit booster on historical source |
| challenge | Nine-bit booster after the old agreement challenge |
| critical | Both nine-bit boosters, unit slope, audit weighting with history |
| current | Same weighting without historical preference |
| draws, conditional, exact | Three paired T1 readouts on historical source |
| calibrated | Exact historical-source readout with audit-weighted slopes |
| adaptive | Both sources, both boosters and exact LI, all slopes with history |
| without_li | Adaptive excluding the LI expert |
| without_history | Adaptive with equal source odds |
| hard | Adaptive probabilities thresholded above .5, ties go to zero |
| semi, joint | Same unthresholded adaptive probabilities with feedback |

All identity metrics for the last three use the frozen adaptive
probabilities before any threshold or feedback. The identity
classification summaries separately count ties. Responses never
alter identity records, source weights or historical knowledge.

## Effect estimation and directional decisions

The experimental Amarth routine in
[paired_effect.py](../../../platform/amarth/tests/paired/paired_effect.py)
uses a working product of marginal forecasts q for the twelve orientations.
It intentionally omits dependence due to shared source and lot uncertainty.
It is exact under this working product and the declared Gaussian response
model only. It does not integrate a joint posterior over source quality.
Its finite-mixture calculation requires no Monte Carlo approximation.
This is separate from the DoWhy studies.

For sign vector s in {−1,+1}¹² let T be its inner product with D. Start
with τ distributed N(0,4). The assignment weight is the product mass times
the integral of the likelihood raised to η against this prior. Up to
terms common to all orientations the log multiplier is
η² T² / (2(.25 + 12η)). Retain zero-mass exclusions. Conditional on s,
the effect distribution is N(T / 12.25, 1 / 12.25) for **every** η.
Use all supported orientations out of 4,096. Use cut η=0 for all except
semi η=.5 and joint η=1. Never select η from the evaluated responses.
There is no feedback from a released estimate to its own evidence.

Report posterior mean, central 95% mixture limits and probability of
positive effect. Decide positive above .975 and negative below .025.
Otherwise abstain on direction. This is a declared decision rule under
a continuous working prior. It gives no posterior mass to an exact null.
It must be evaluated separately on sharp nulls. Abstention on direction
does not discard the point estimate. It is a different task from a
refused fit in the original protocol.

## Before opening grades

Freeze the generator, worker code, selector, grader and this document
by signed revision or digest before a single draw. Commit a fresh 32-byte
seed by digest before use. The custodian generates four fixed consecutive
blocks of 1,000 privately. First publish the four masked inputs only.
Each 1,039-byte record includes a 16-byte opaque key, layout, two counts,
twelve **zeroed** label bytes and 144 comparisons of seven one-byte codes.
Check size, domains, order, digest and distinct identifiers. No response,
grade, generator or seed is a runfile. Require all four first actions,
complete manifests and matching model digests before opening the current
audit bits to the selector. Freeze all ordered forecasts before releasing
the responses. Release only key, twelve observed differences and thirteen
vectors of twelve probabilities as big-endian binary64 to each fit action.
Each phase-specific input is a raw-body SHA-256 line followed by one
lowercase hex line, both LF terminated. Verify hashes against an external
opening record. Join solely by exact order and key. Seal all fit outputs
before opening the truth. Check all memberships, cost records and every
estimate. No result-based stops or substitutions. Incomplete actions,
provider errors, contamination, failed integrity or exceeded caps invalidate
the qualification and remain on record. Only retrieval of already
completed artifacts can be retried.

Use the same isolated BuildBuddy Linux worker request and one numerical
thread for each test, with no Bazel test-result reuse and one attempt.
The linkage and fit actions each allow 1,800 wall seconds per block.
The fit process has 8 GiB address space and allows 600 CPU seconds per
policy per block. Rotate the 16 calls cyclically by within-block index.
No sharing of fitted response summaries across arms. Report actual clocks,
shared preparation and resource maxima separately. The controller,
execution and local custody are trusted research components. This
procedure does not attest hostile isolation, independent legal custody
or production permissions. Separate numerical readers check scientific
claims. They do not make a local operator into a separate authority.

## Fixed analysis and failure rules

One independent unit is one environment, never a pair, Gibbs state or
policy. Report per-environment capped loss min(1,(mean−τ)²) including
every estimate, unbounded RMSE and bias, interval coverage and width,
correct and wrong directions among alternatives, false direction
declarations on nulls, abstentions, identity Brier, false and missed
links, ties, ten fixed left-closed calibration bins (last includes one),
and CPU and wall costs including median, p95 and p99. Keep decisions
and estimates separate. Also report paired squared distance of each
approximate LI probability to exhaustive LI. That discrepancy measures
numerical approximation under one law. Disagreement with truth at the
exhaustive score still includes model and irreducible measurement error.

The five co-primary comparisons are history → critical, current → critical,
history → adaptive, without_li → adaptive and without_history → adaptive.
A gain is the earlier minus later mean capped loss. For each use the
paired within-stratum sample variance v_h over each of the 30 fixed
profile × layout × effect strata. Estimate SE as
sqrt(sum_h n_h v_h) / 4000. Require gain − Φ⁻¹(.99) SE strictly above .02.
This Bonferroni rule over five one-sided contrasts uses an asymptotic
normal approximation, not a finite-sample guarantee. At paired standard
deviation .25 the approximate 90% power planning difference is .0343.
Effects below the margin cannot pass by increasing precision alone.

Also report descriptive paired 95% intervals by profile and overall for
the five comparisons and challenge → critical, draws → conditional,
conditional → exact, draws → exact, exact → calibrated, adaptive → semi,
semi → joint, adaptive → joint, hard → adaptive, first → history and
limited → history. Preserve false declarations added and removed.
A win against static history does not prove memory useful against
current-only selection. Use the explicit exclusion contrasts. No
comparison establishes better distributed authorization, calibrated
coverage in a new population or production readiness. An aggregate null
frequency outside 3–7% at the nominal 5% or observed interval coverage
below 93% blocks calibration acceptance. Inside those screening ranges
there is still no automatic acceptance or release. No policy is promoted
on the basis of this synthetic experiment.

## Pre-draw adjudication

Adjudicate each registered loss contrast independently. The joint claim
requires **all five** margins and both candidate screens (critical and
adaptive). For each candidate include both endpoints of the allowed
range, 60 through 140 false declarations in 2,000 nulls and at least
3,720 covered out of 4,000. Report the same diagnostics for every other
arm. These are descriptive screens, not equivalence tests. No rule
licenses selecting a winner post hoc.

Check byte equality outside the twelve masked slots, common key order,
equality to the historical choice from the two flat counts, all three
copies of the adaptive forecast and every physical fit vector. Reproduce
probabilities within 2e−12 absolute error and the same hard choices.
Require posterior means, positive mass and CDFs at the two limits within
5e−12 of their independent values or target probabilities and identical
directions. Check the grade within 1e−12 and decisions and counts exactly.
Record approximation discrepancies over trial positions, route weights,
common scoring and routing clocks, per-fit charges and worker peaks.
Neutral components contribute to both source and model weights.
An external digest register binds the offline readers and releases.

The reference [constant transport check](https://app.buildbuddy.io/invocation/cf57a3fb-e391-4a83-b643-8b7665269e76)
fixes the following SHA-256 values before drawing any study unit.

| Artifact | Digest |
|---|---|
| model.json | `1eb4ad3d76d6dd0cb293e5d40f35cde919681a9ba2ea4207497a3fa521460956` |
| flat.json | `8d595a6eee455eeb7a467525b2202f08c502c99cb34dc16dc01154ebe7ea1422` |
| restricted.json | `447dc3d1f9722a087eb407a00a70e3fa7c26a66d6b824bdd5f2f74d85eeadcfe` |
