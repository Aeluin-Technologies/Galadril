# Controlled cooperation and release gates

This record follows the original [historical reconciliation](README.md).
The [scientific evidence register](../../../../../benchmarks/science/cooperation/RESULTS.md)
contains the inputs, prior exposure, before and after comparisons, ablations
and operational limits. Its 100 development and 200 validation environments
remain separate. No donor-family result exists.

## Integration map

The audited Galadril base is `516a95ade48c9ce3acb9ce824c6552a1f478a0b8`.
The [finite proof](https://github.com/Aeluin-Technologies/Galadril/pull/283),
[binary mediation](https://github.com/Aeluin-Technologies/Galadril/pull/284),
[portfolio](https://github.com/Aeluin-Technologies/Galadril/pull/285),
[industrial alternatives](https://github.com/Aeluin-Technologies/Galadril/pull/286),
[foundation](https://github.com/Aeluin-Technologies/Galadril/pull/288)
and [custody](https://github.com/Aeluin-Technologies/Galadril/pull/289)
are reviewed as separate scopes. The
[pilot](https://github.com/Aeluin-Technologies/Galadril/pull/292)
and [corrected execution](https://github.com/Aeluin-Technologies/Galadril/pull/293)
retain the initial evidence and every execution correction in sequence.
Review all dependencies before any merge. These drafts are not release authorizations.

The signed joint revision `5dabb7104dc08e37f2d65c9f6134b2df68725836`
combines those scopes. All 40
[focused targets](https://app.buildbuddy.io/invocation/b9258d25-974b-4a05-997a-a74837b81b01)
passed, including PostgreSQL, the Vision journal participant, RCA, weak
breaks, the portfolio and mediation. Seven ran in that invocation and 33
used prior test results. The two benchmark actions are separate uncached
runs. The mandatory per-environment rotation includes abstentions. Each
child receives the same frozen blind projection before choosing a score
vector. Exhaustive LI versus the same law, sampled LI versus exhaustive,
and GOL or ESKG versus a flat export are separate questions.

At `60680d0a01ffc0d1c45c24863e1321618ddbc0d5`, tree
`739da47263afdf75527e2dacc1b28faa985b683b`, only the
[worker contract test](https://app.buildbuddy.io/invocation/d29a51bd-5183-4033-a1a4-090048ce0cd7)
and its Bazel definition changed. It exercises missing and invalid tokens,
resource calls and rejection of partial replies inside instrumentation.
[Architecture, manifest and type gates](https://app.buildbuddy.io/invocation/62fb3060-50f2-4883-a0de-d4b48018861f)
reported clean Ruff checks and 110 BasedPyright errors across 1,391 files,
the same count as the base, with none on the 200 changed paths. The
[instrumented suite](https://app.buildbuddy.io/invocation/80ed7ae6-59e1-4eea-845a-54efea5550c6)
passed 641 targets. The
[strict complexity and coverage gate](https://app.buildbuddy.io/invocation/b2cae00b-5670-4c72-8455-dc50dae4e035)
failed. Its log contains 585 CRAP blockers, including functions on the
modified PostgreSQL and Gateway paths without measured coverage. E2E passes
cannot substitute for line coverage. This is a release blocker.

## What the real services checked

| Boundary | Executed evidence | Limit |
|---|---|---|
| Gateway and GOL instance knowledge | [Gateway, lifecycle and pipeline](https://app.buildbuddy.io/invocation/aa549020-9ce9-494a-b24c-64b4b2fd24b4) passed. Distinguish the immediate predecessor used for recovery from current custody. A conflicting suffix prevents current publication. | The business key covers one revision chain and authorized purpose. The final external disclosure remains outside the journal transaction. |
| PostgreSQL | [Journal and contention](https://app.buildbuddy.io/invocation/0003f622-589c-47d3-a83e-cf994e9f6ed3) exercised recovery, divergent state and concurrent operations. | A database transaction can serialize a local frontier. It cannot certify remote issuer continuity. |
| ESKG v2 with the Vision participant | [Atomic recovery](https://app.buildbuddy.io/invocation/17941986-e058-4653-8fad-81c42f265cdb) and the joint run checked a real PostgreSQL transaction, an approved replay, seven metadata substitutions across four actions, and substituted receipt candidates. | The host authority is controlled. An unrelated live study cannot acquire use rights from the replay fixture. |
| Live event access | [Three successes and two unfinished controls](https://app.buildbuddy.io/invocation/40d0421e-3580-4328-9547-6f37714a355a) include the ESKG authority, heterogeneity and checkpoint tests. The hosted runner interrupted the causal investigation at its one-hour limit. | The following recovery scenario never ran in that invocation. Preserve this failure even after a separate run. |
| Signed study recovery | [First isolated scenario](https://app.buildbuddy.io/invocation/51d45086-95e6-498e-995a-30c58703c3d9) completed all 36 inference, 36 resolution and 36 sink jobs. The causal step returned `deadline_exceeded` in `execute`. | No successful recovery, restart or live revocation can be inferred from this run. The available diagnostics do not identify which internal await expired. |
| Shared revision, real authority probe | [Joint recovery scenario](https://app.buildbuddy.io/invocation/7d79bccf-a6c2-4384-9a33-377c70c988b1) failed on the eleventh resolution with `unavailable` in `handler`. Ten sinks completed. | A separate failure during collection. The authorization assertions still had no opportunity to execute. The earlier deadline can occur during permit settlement after a database commit. Always reconcile the effect marker before retry. |
| Verus | [Pinned verifier](https://app.buildbuddy.io/invocation/356fd7c4-62ef-4c9d-aba5-491f27afc80b) discharged 15 obligations. Replacing inclusive selection with an exclusive comparison yielded 14 successes and one expected invariant failure. | The proof concerns the finite ordered reference search and its predicates. It does not cover the standard library search implementation, SQL persistence, authorization or empirical identification. |

## Conditions on a single authorized study

1. Gateway must authenticate the same tenant, actor, purpose, audience,
   direction, operation, input roster and historical cut that Vision
   admitted. Bind each result and proof to the original bytes and attempt.
2. The authorized owners must supply distinct approved witnesses for
   mechanism, identification and estimation of that very study. An existing
   assumption or retrospective linkage judgment cannot fill a witness slot.
3. Record the pending obligation before the effect. Activate the receipt,
   current head and local effect marker in the same PostgreSQL transaction.
   Recovery must reread the same business key and authenticate the current
   settled head independently. Recheck historical rights before use.
4. Keep the candidate private if the rights epoch, receipt or predecessor
   changed. Refuse ambiguous recovery. A corrected study must create its
   own linked revision and invalidate dependents. A newly granted right
   cannot authenticate a previously undelivered effect.
5. Test revocation after persistence and through actual delivery with an
   independently enforced disclosure fence. A post-write recheck by itself
   leaves a race. Never fall back to a legacy success on failed v2 admission.

Ordinary Vision studies persist in `public.causal_runs` with signed execution
checkpoints. The private Rust participant uses a separate approved dossier
and controlled recovery authority. The installed live authorities do not
provide all three same-study witnesses or a live implementation of that
recovery authority. The two chains cannot be joined by changing their
tenant, operation or audience strings. Preserve the existing release
boundary. No automated acquisition, causal feedback to identity resolution,
production journal migration or new scientific profile is enabled here.
