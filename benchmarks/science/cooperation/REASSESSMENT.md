# Autonomous first pass and conditional review, version 1

This is a new public validation experiment. The signed commit containing
this file freezes the design before acquisition. [The original factorial
protocol](PROTOCOL.md), its primary comparison, published negative results,
and all earlier designs remain unchanged. No operational routing is enabled.
No model selection, threshold changes or additional populations after the
freeze. A null result, a safety failure, or an incomplete study is publishable.

## Scientific scope of the claim

The task is the allocation effect from the original split registers. A
correct graph, randomized assignment, complete registration, consistency,
positivity and no interference are assumptions. Reconstructed exposure can
invalidate identification. The estimand, responses, adjustment set and
DoWhy 0.14 estimator stay fixed. A gain in this experiment would measure
better measurement or conditional decision making. It cannot establish
better structure discovery or identification under unknown confounding.

The earlier matched comparison lost estimates on tied ownership scores and
absent overlap. A selective rule can avoid a loss of support by keeping A.
It can still harm a correct answer when changing a supported measurement.
Protect and report the two events separately. Nothing here resolves the
earlier two-of-five margins, calibration failures, absence of an established
gain for historical preference, or the rise in wrong unique RCA diagnoses.

## Contract

The test-only Amarth reassessment package takes an authenticated scope,
trusted scientific source, live authority and in-memory calibration. The
composition root binds the tenant, caller, estimand, revision, snapshot,
method versions, sampling law, resource schedule and validity domain.
The source checks assumptions separately from method rank. It must supply
complete, canonical source roots, prior derivations and all withdrawals,
reject recycled environments even under new aliases and reject a domain
after material drift. Missing calibration leaves A intact. Each read is
authorized by method. Every disclosed result is checked again for read
and release rights. Denial aborts the operation. Invalidated evidence stays
in the authorized history with no publishable conclusion. A durable writer
must fence the current revision and revocations at commit.

1. Execute A. Store the immutable analysis, including a refusal or a missing
   point. Only support, the public schema indicator and the trusted context
   enter the selector. No outcome magnitude, oracle grade, profile, source
   score, execution time or future information enters this decision.
2. Select at most one registered supplement within budget. A method that
   has lost scientific admissibility cannot run. Never shop for alternatives
   after a refusal. Retain the original when the supplement lacks support.
3. Examine both lineages, alignment, scope, validity and measurement basis.
   A changed, checked measurement can replace a point under the calibrated
   rule. Conflicting intervals or unresolved premises suspend the conclusion.
   A measurement revision with the same effect records agreement. Disjoint
   roots alone never suffice for corroboration. Require explicit independent
   justification and overlapping prespecified intervals excluding zero in
   the same direction. Never average estimates or tighten intervals on the
   strength of agreement. A review cannot feed its conclusion into linkage.
4. This experiment supplies shared sources and no selection-valid intervals.
   Consequently no independent corroboration can be asserted. GOL verifies
   field roles. ESKG supplies the original revision-one audit, with simulated
   authority. LI supplies draws or exhaustive measurement probabilities.
   The experiment tests neither a distributed security boundary nor ESKG's
   wider causal memory. The domain contract requires those external checks
   before any operational use.

## Decision rule

A conservative fallback is motivated by [Thomas et al.](https://proceedings.mlr.press/v37/thomas15.html).
The risk-control design separates candidate specification from evaluation
as in [Learn then Test](https://arxiv.org/abs/2110.01052). We restrict feedback
at the identity boundary, informed by [Carmona and Nicholls](https://proceedings.mlr.press/v108/carmona20a.html)
and the joint linkage alternative of [Guha et al.](https://arxiv.org/abs/2002.09119).
This implementation selects among frozen decisions. It does not fit a joint
posterior or estimate a Bayesian module weight.

Use the twelve original paired arms. A is autonomous. Ten potential
supplements are AG, AE, AL, AGE, AGL, AEL, AGEL, challenge, challengeL and
exact. Exclude matched from selection because its probabilities must be
identical to AGE. The original source challenge is fixed. Every alternative
rule uses its own supported fit and ownership scores or falls back to A
together with A's ownership scores. Never condition calibration eligibility
on support of the supplement. Use four strata given by support of A crossed
with the visible layout, the two states of field alignment from the existing
schema. A has zero incremental cost. Charge one unit for each of G, E, L
and source challenge used. Charge exact like AGEL. Cap the increment at
four units and one supplemental fit. The unit counts capabilities. It is
not an estimate of CPU time. All decisions use the same available packet,
rights, zero extra acquisitions and the same maximum two-fit budget.

Within each stratum, use independent environment-level paired gains D on
[-1,1] for two losses. The effect loss is min(1, absolute error) squared
and is one on abstention. Identity loss is the mean Brier score over all
24 ordered bookings including ties. Gains equal loss(A) minus loss(rule).
For each margin m in [0,1] use the following fixed mixture, inspired by
[Waudby-Smith and Ramdas](https://arxiv.org/abs/2010.09686).

    E(m) = mean over k=1..8 of product over i of
           [1 + 2^(-k) (D_i - m) / (1 + m)]

Under a conditional mean at most m each factor is nonnegative with
expectation at most one. Under independent draws within each stratum,
conditioning on membership, the same holds for the product and mixture.
Markov's inequality and a union bound give simultaneous one-sided
certificates at family risk .05 over 10 × 4 × 2 = 80 comparisons.
Require E(m) > 1600. Invert the monotone mixture in log space with 24
bisections, taking the lower endpoint. Zero records no certified improvement.
Require positive bounds on both losses. Maximize the effect lower bound
per unit, then prefer lower cost and lexical order. This is a conservative
decision criterion, with no optimality claim. Neither a proper-score gain
nor the certificate guarantees calibration or safety per individual.

## Registered evaluation

Use two new public populations of 1,600 each. For calibration then evaluation
use SHA-256 of ASCII amarth/reassessment/v1/ followed by the phase name
(calibration or evaluation) as the key bytes. Generate indices 0 through
1599 in the validation family, eight consecutive shards of 200 per phase.
These draws share the slip generator with older studies. They measure
within-family replication. No test-family input, private key or reserved
example is authorized. No acquisition of evaluation until calibration is
complete and the certificate hash has been pinned.

The sole primary gain is A minus selective in mean effect loss, including
all 1,600 environments. Require its one-sided 95% empirical Bernstein
lower bound to exceed +0.02 using the existing factorial implementation
of [Maurer and Pontil](https://arxiv.org/abs/0907.3740), theorem 11.
Also require the one-sided exact 95% upper limit on the proportion of
initially correct decisions lost or made wrong to be at most .02, with
a nonempty denominator. A decision is the unique nearest simulated state
among -1, 0 and 1. Half steps or missing estimates abstain. This is a
simulation diagnostic. Require no increase in pooled Brier or ten-bin
ECE versus A and no decrease in answer count. All criteria are necessary.
They are insufficient for production activation or a universal benefit
claim. Explicitly retain all failures.

Report the twelve arms, selective, and a two-fit comparator that always
requests challenge, falling back to A on unsupported fits. Compare paired
gains, descriptive two-sided Student intervals, common-support RMSE, bias,
decisions corrected versus harmed, abstentions, null errors, calibration,
ties, and conditional 95% Welch coverage with availability. Those intervals
ignore assignment uncertainty. Preserve the earlier matched minus AGEL
contrast as secondary. Report factorial interactions and damage by stable,
stale, ambiguous, near-exact and comparable profiles without confirmatory
subgroup claims. The challenge rule checks agreement rather than mechanism
drift. Exact reuses AGEL's transfer. The flat and empirical solvers differ
in more than sampling. The historical matched and original AGE decisions
must agree. No effect can be credited to a transport format merely because
an arm uses the corresponding information.

## Custody and reproduction

On BuildBuddy Linux use the [existing optimized invocation](RESULTS.md)
with explicit targets under //benchmarks/science/cooperation. Use one test
attempt, no test-result cache and no local fallback. Select the eight
review_calibration_N targets. Each seals outcome-blind decisions and runs
the original balanced rotation with the same off-process estimators.
Check the Git tree, shard coordinates, roster order, packet and output
digests against the remote actions. A refusal by a provider or a missing
artifact invalidates the run. Preserve every interrupted invocation.
Recover transport only using identical bytes and coordinates. Never redraw.

For review_calibrate.input, concatenate ASCII calibrate and each ordered
pair of review.jsonl and grades.jsonl as fields separated by one NUL byte.
Compress with zlib and prefix the compressed bytes with their raw 32-byte
SHA-256. Supply as an uncommitted input at the package root to the manual
review_calibrate target. Commit the certificate hash before running any
review_evaluation_N. Repeat the envelope with the word evaluate, appending
the original observations.json as the last field. Run review_evaluate
with review_evaluate.input. Verify the input, certificate, path and result
hashes and source disjointness. A changed certificate voids evaluation.

The replay refits A first and invokes only the selected measurement's fit,
cross-checking the sealed estimate to absolute tolerance 1e-9. All potential
linkage scores were prepared before outcome access, so this measures lazy
estimation and conditional use of evidence. It does not measure live,
on-demand acquisition. Report measured lazy wall percentiles including
the DoWhy twin, CPU, peak RSS and charged component times separately.
The latter sum recorded linkage and Amarth times on the selected paths.
Charge exact the full AGEL linkage. Show common context and acquisition
costs separately. No end-to-end speedup follows from amortized costs.
