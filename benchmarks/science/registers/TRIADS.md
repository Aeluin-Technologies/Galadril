# Three observations per booking, development protocol

This extension of [the two-record experiment](README.md) keeps the original
streams, thresholds, training artifact and adverse findings as regressions.
Measure the effect of extra fields within a fixed classifier family.
Compare two complete pipelines at equal information. This second contrast
cannot attribute a gain to equality alone because training, explicit
prior structure and sampling all differ.
It does not estimate the value of history, a semantic channel or live service
integration. All experiments here are public-seed development runs.

## Units and independent tapes

Use the existing length-framed development generator with new first name
`triad-v1`. Each of three profiles has 100 independent environments with
24 independent bookings. Freeze all profiles before observing results.
Apply the original randomized allocation and outcome equation with effect
one. Record 0 is the enrolled index. Record 1 is the benefit receipt. There
are two eligible entrants. Record 2 is a separate administrative observation
that can belong to a person outside the eligible pair. No identities or
measurements cross bookings.

Draw Z independently with probability one half. The receipt concerns the
index iff Z=1. Choose one of three tokens uniformly to determine the extra
record's identity, copying record 0, copying record 1, or introducing a
fresh person. In order 000, 001, 010, 011, 012 the probabilities are
(2,1,1,1,1)/6. This is the size-three Ewens law with concentration one.
It is a deliberately matched structural assumption. Never supply the token,
world, allocation, outcome, error regime or oracle graph to a linker.

For each of 01, 02, 12 independently generate three fresh categorical
comparisons using the original 8, 16, 32 alphabets. The three pairs use
different fields, even at their shared endpoint. Conditional on the world
the three measurements use independent randomness. This explicit assumption
prevents counting a copied field twice. Redraw probabilities in pair order:

| Profile | 01 | 02 | 12 |
| --- | ---: | ---: | ---: |
| stable | .20 | .20 | .20 |
| direct_damage | .65 | .20 | .20 |
| bridge_damage | .20 | .65 | .65 |

Reuse the 8,192 original balanced training rows for 01. Keep each original
Z and draw exactly one extra identity token per training booking. Derive
both auxiliary equalities from this same partition, then generate 02 and
12 fields from independent training streams under the stable law.
One training roster, one target label per
row, no evaluation outcomes. Pin the model and all measurements. Each
inference run must receive the complete roster or fail. The trusted parent
keeps grading truth in memory. Private synthetic Cedar and GOL authorization
is required for the LI transfer. No claim of hostile-host isolation.

## Methods and falsification

* Direct ablation uses the existing scikit-learn 1.9.1 logistic score on 01.
* Matched flat A uses scikit-learn HistGradientBoostingClassifier on all
  nine equality bits with random_state 0, early_stopping false and other
  defaults. Freeze predictions for all 512 patterns and the training digest.
  Repeat this classifier with 01 alone as the matched measurement ablation.
  Reserve the original logistic 01 score as a second descriptive control.
* AL uses the existing trained logistic transform on each pair's bits. Under
  balanced training, apply its natural log odds once per pair. Require all
  three transformed scores as approximations, never as known likelihood
  ratios under degradation. Require all
  three edges in canonical order and no additional votes. Use LI's registered
  EwensPitman prior (theta 1, discount 0, GeneralClustering). No constraints
  on the five partitions. Retain the entire LI/GOL exchange for each solve,
  including two chains with 32 burn-in sweeps and 64 draws each.
  The primary AL decision uses the retained frequency for 01. Compare the
  provider's conditional marginal estimator separately.
* LI registry exhaustive search on the same energies and law is a bounded
  differential oracle. Require exact status, all five states, zero omitted
  mass and agreement with independent five-state weights proportional to
  (2abc,a,b,c,1) where a,b,c are odds for 01,02,12. Compare all three
  sampled marginals and the empirical joint distribution to this oracle.
  Retain the exact 01 action as a numerical control.

The primary contrast is the loss of matched A minus the loss of AL in
each profile. Keep ties unresolved, require full support, reuse the pinned
Amarth and direct DoWhy 0.14 checks and the original loss, inference and
10,000 paired environment bootstrap rules. Additional comparisons with
the direct-information ablation, conditional and exact routes are descriptive.
Report all denominators, false links, refusal counts, bias, RMSE, binary Brier
scores and numerical errors. Do not select or tune by these results.
The profile intervals are exploratory, without a family-wide success claim.

## Propagating uncertainty

Before receiving responses, freeze all assignments and partition draws.
For each environment and draw ordinal, take that entire three-label
partition within each independent booking and derive its exposure by
equality of labels 0 and 1. The aligned 24 assignments define one conditional
table. This product coupling requires independent booking streams and
conditioning on the one shared frozen artifact. It is invalid under unresolved
cross-booking links or common stochastic model parameters. Never independently
redraw a pair marginal. Evaluate every distinct assignment table with Amarth
and direct DoWhy, retaining an ordered mapping for all 128 occurrences.
Reuse identical tables only within the same response roster. Keep missing
support, all multiplicities and sign changes. Do not average effects, claim
independent draws or return any causal evidence to LI.
Foreign model pins, substituted scores, reused seeds, reordered inputs or
incomplete streams withhold the run. Replace the response tape alone and
check unchanged transfer bytes. Reconstructed exposure does not inherit
the allocation guarantee.

Archive worker counters and per-phase costs. Provider call ceilings, data,
refusal rules and worker properties are shared across point comparisons.
The extra conditional fits are sensitivity diagnostics outside the primary
cost contrast. This shared process cannot establish equal runtime or
production performance. No calibration, external validation or deployment.

## Trust boundary clarified after implementation review

The trusted parent binds the ordered input fields, aliases and scores. Before
IPC it checks the frozen scikit-learn artifact and all score bits against the
eight predictions observed in the earlier two-record regression at ee1c6c89.
These checks can reject the run, never change a prediction. A platform with
different floating point results requires separate qualification. The Rust
reader checks the LI/GOL handoff. Python checks the echoed inputs, exact law
and framing and keeps a digest of the bytes. It does not authenticate a
hostile subprocess or independently validate a GOL proof.

The three observations, three comparisons, model and prior correspond to
eight ordered references. The fixture authorizes the entire synthetic view
with a common dependency. It does not test independent source revocation,
distributed commits or a live authority. Sign sensitivity counts environments
where different retained partitions give both signs for the same observations.
It neither measures temporal transitions nor estimates a causal probability.
