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

## Integration with packaged plugins

The qualification branch now includes upstream PRs
[#290](https://github.com/Aeluin-Technologies/Galadril/pull/290) and
[#298](https://github.com/Aeluin-Technologies/Galadril/pull/298) at
`c345fd7f4982dc25aa1fd5205266506acf365d3b`. Signed merge
`7e47c0eac1b57cbfae29ffb8b9c52b1593369e64` has tree
`2587e6020a5c6177671564684fe68d7a5039a10d`.
Independent comparison of the four trees recovered the same scientific
delta across 212 paths. The two BUILD conflicts retain the upstream packaged
application control and the external GOL contract, the ESKG schema and the
manual Vision recovery target. The Python search path retains both changes.
No study, treatment, scoring rule, label, provider or admission policy was
changed to obtain these results.

The [packaged application, smoke, Gateway and checkpoint controls](https://app.buildbuddy.io/invocation/c30e27a3-5070-47a2-a563-335c9fa8c096)
passed. The [updated main](https://app.buildbuddy.io/invocation/02abc572-6637-4170-93dd-e2b6836381e6)
and [assembled candidate](https://app.buildbuddy.io/invocation/3b6c7ac2-b2c3-48b7-a1f8-e4d16343e961)
reported 158 type errors each over 1,216 and 1,303 files respectively.
None were reported on the changed paths. The former 110-error count was
relative to the earlier main. Check the two comparisons separately.

### Checkpoint and recovery evidence

On `12e2edfa313c74a3ee710454f93009d9d005f7d6`, before the plugin merge,
[41 targeted controls](https://app.buildbuddy.io/invocation/8e5b04c7-39f8-46bb-9cff-909a1ea0c8de)
passed. The following evidence describes separate boundaries.

* An [extracted role check](https://app.buildbuddy.io/invocation/08499a09-e9da-458a-b120-e53273a827bc)
  accepted a foreign predecessor when given only adjacent revision numbers.
  Admitted histories already checked scope. The role selector now repeats
  the scope check, requires a positive revision, and distinguishes exact
  current from an immediate predecessor. This was an isolated check,
  without evidence of unauthorized disclosure by an admitted caller.
* The [initial](https://app.buildbuddy.io/invocation/ee456fda-4d60-46c6-bb6a-feb082bf3141)
  and [expanded](https://app.buildbuddy.io/invocation/02df1c5f-c736-4b60-9f21-e8cdf3c42fb2)
  fixture runs refused publication with PostgreSQL durability disabled.
  The [two focused tests](https://app.buildbuddy.io/invocation/661b3e0b-8354-4479-b042-b280304ea867)
  passed with fsync enabled. A non-bypass application role observes the
  old frontier and pending correction on refusal. No activation, result
  or outbox entry exists for that correction. Current recovery, stale
  writing and a wrong historical pin are refused. The exact predecessor
  can be checked. Retry advances the frontier and clears pending state.
  This exercises the real adapter with synthetic host decisions and
  empty claims, distinct from distributed admission.
* [The live investigation](https://app.buildbuddy.io/invocation/90e38ed8-f2b8-4829-8610-94b93686b884)
  used a known structural system. Adjusted direct, indirect and total
  estimates agreed with 1.5, −1.25 and 0.25 within 0.05. The hidden
  alternative produced no estimate. It exercised the browser and the
  Gateway, Vision, Amarth and Analytics path. The recorded scenario took
  1,029.86 seconds and the full fixture before teardown took 1,516.80.
  This is one integration measurement on `60680d0a`.
  [Conditional heterogeneity](https://app.buildbuddy.io/invocation/88015f24-1880-4a6a-8a4b-efd1ce02b3d0)
  and [three authorization and lifecycle controls](https://app.buildbuddy.io/invocation/0601250b-755e-46cb-8f29-8bc76d3fe83a)
  also passed there.
* A [diagnostic run](https://app.buildbuddy.io/invocation/0042c679-f3cd-49af-b016-00e6bcb17034)
  with timeout markers on failure passed in 1,567.8 seconds. It therefore
  provides no failing marker and explains neither previous failure. It
  checks signed checkpoint bytes, mismatched proof and tenant rejection,
  Gateway restart, SpiceDB withdrawal and restoration, and an unchanged
  persisted row. Its unsigned diagnostic overlay is excluded from all PRs.

### Empirical ingestion

The missing-clearance failure at reservation reproduced on
[original main](https://app.buildbuddy.io/invocation/e3537a6f-d300-4f3c-8412-03a882fc5da2)
and the [prior assembly](https://app.buildbuddy.io/invocation/4805529d-60b7-4b54-b0b1-ee3211cfd595).
The fixture expected the first denial too late and matched private
wording. On the [corrected fixture](https://app.buildbuddy.io/invocation/c575ef5f-4a19-4cb9-8308-b324af2f0a25)
the writer is first refused a reservation, then grants are checked again
after staging. Withdrawing the narrow test clearance prevents promotion
and leaves the raw key absent. Restoring it permits the same ticket.
The GraphQL code alone cannot establish the cause. The controlled
changes and successful neighboring requests are necessary evidence.
This run reached 24 empirical inference jobs, 14 resolutions and six
sinks before a handler returned unavailable during resolution. It does
not establish end-to-end success or a common cause with the other failure.

### Recovery and instrumented coverage after assembly

The uninstrumented, signed
[recovery on the pre-plugin assembly](https://app.buildbuddy.io/invocation/293d9179-5d31-4f40-9f5e-39590e704c98)
passed in 1,252.6 seconds. On the assembly containing the plugin updates,
[the same scenario](https://app.buildbuddy.io/invocation/6822d3fa-7b50-439d-8ff3-4af65ae4e549)
passed in 1,207.7 seconds alongside the checkpoint test. The tests
exercise an actual Gateway restart, a persisted Vision result with a signed
checkpoint, refusal on
substituted proof, result or tenant, removal of SpiceDB grants, denial on
restore and use, and fresh authorization following grant restoration.
They check the selected persisted fields again. The test settles an
unused transfer without publishing a message. The earlier failed runs
remain evidence of operational uncertainty.

The study summary comes from `public.causal_runs`. Recovery reauthorizes
the result and checkpoint in `public.pipeline_executions`. Neither
operation grants permission to
reuse an ESKG v2 dossier for another study. All five conditions above
still apply. In particular these runs do not establish atomic withdrawal
through final delivery. No new profile, route or authority was enabled.

The [42 fresh focused tests](https://app.buildbuddy.io/invocation/a0de961a-5152-491b-b221-fdb4583f5ca7)
include the cooperation contracts, scientific profiles, Rust core and
Verus target. The [replay register](../../../../../benchmarks/science/cooperation/RESULTS.md)
separates the unchanged registered decision from the subsequent
measurement-error and specificity audits.

| Matched instrumentation | Target outcomes | CRAP above 30 | Missing coverage diagnostics |
|---|---:|---:|---:|
| [Main with the same test harness](https://app.buildbuddy.io/invocation/48d2d3d7-d582-4170-9db8-c19d1ea8257d) | [590 passed](https://app.buildbuddy.io/invocation/47e57beb-ded0-4d65-8412-545ebda6c4f2) | 554 | 1,495 |
| [Assembled candidate](https://app.buildbuddy.io/invocation/b6e97a6e-30bf-4797-be63-a36303f64294) | [622 passed](https://app.buildbuddy.io/invocation/d89ae0e0-ff1b-47de-8c5d-32adb9156423) | 547 | 1,582 |

These are passing target outcomes. The logs show 589 of 590 and 135 of
622 fresh executions, with 1 and 487 cached results respectively.
Both strict checks failed. The reference added five target selections and
the isolated provisioning fixture to the upstream tree for a matched
comparison, yielding tree `d9b6c1ecbfe87f122d9d1610d02d4225ef827bae`.
The two LCOV SHA-256 digests, in order, are
`a479d24a5c410748ace234e43d7bf701ce6686968fb4b2772087a1ee0fa3aaf0`
and `f716249a857998bd545c85853cf8eb12e81d31cffa003b478cc13946cdba186c`.
By file and function name, eight high scores disappear and one appears.
Gateway `Session::prior` at `projection.rs:142` has complexity 6, zero
measured coverage and CRAP 42. There are also 88 new missing-coverage
entries and one removed. The evidence includes 371 confirmed lines in
the PostgreSQL implementation and 161 in Gateway custody. No confirmed
lines were obtained for the Rust-launched Python replay and provisioning
programs or the Gateway knowledge support module. Service successes do
not repair missing source-bound coverage. No threshold was relaxed.

### Whole-workspace evidence

Before integrating the plugin updates, two batch inventories each covered
all 723 labels, including cached outcomes, at `60680d0a01ffc0d1c45c24863e1321618ddbc0d5`
and `12e2edfa313c74a3ee710454f93009d9d005f7d6`. Each batch collection
had 720 passes and three failures. On the latter revision these were

* [The assistant journey](https://app.buildbuddy.io/invocation/51386f3d-a8bb-4caf-91e0-96c19e73987b)
  timed out waiting for a terminal causal state. The snapshot had
  37 completed jobs in each collection stage and one causal job marked
  running. A deferred attempt can also keep that state. It does not time
  the algorithm itself.
* [The empirical journey](https://app.buildbuddy.io/invocation/3d92073c-68c8-4dea-af25-b01d33bb4424)
  reached retrieval after the randomized trial. The scoped document query
  for a different principal returned a generic rejection or unavailability
  instead of the expected empty result. No disclosure was demonstrated.
* [The projection journey](https://app.buildbuddy.io/invocation/1ba0a59b-1508-44e8-9140-99623d16e6c4)
  timed out on the temporary field. Neither a test deadline increase nor a
  change of the expected answer was applied.

The [Rustdoc build](https://app.buildbuddy.io/invocation/165c4541-6fc4-49b9-8b90-ac967714047e)
passed on the updated assembly. The
[Rust engineering gate](https://app.buildbuddy.io/invocation/687bd920-c6cf-466f-8d76-37f7d740da15)
reported a formatting difference in Gateway `pipelines.rs:1729`.
The [unmodified upstream control](https://app.buildbuddy.io/invocation/648cdbac-36e2-48ac-85d2-ffbebf2687d8)
reported the same difference in the unchanged file. A built label cannot
override the failed aggregate gate.

The [deployed catalog](https://app.buildbuddy.io/invocation/192fd477-bd95-4afd-87ef-671d3bd26003)
lacked `law.administratif` after 60 seconds. Seven packages were returned.
The separate authoring and revocation scenario passed. A read of
[the pinned wheel metadata](https://app.buildbuddy.io/invocation/31484d38-587b-4f53-ac55-e80d20e26091)
on unchanged main confirmed the administrative ontology at 0.6.0,
its required law distribution at 0.4.0 and `law.socle` at 0.7.0.
The manifest digest
`6e0af1d7fdd3375cb78017a4aa5d74450a2c32ac3aafdbb6b357a60f2189a0a9`
also matches the former in-tree package. A declaration and dependency
match do not show successful runtime admission.
The [unmodified upstream scenario](https://app.buildbuddy.io/invocation/372be3b4-da31-45ba-9a30-2b1b352a50ee)
returned the same seven IDs with the same missing package. This observation
predates the scientific delta in the comparison. The internal omission
remains unexplained.

### What the empirical estimate actually checked

On the updated assembly, the
[empirical scenario](https://app.buildbuddy.io/invocation/ccffdc6b-5399-4268-bbb1-40052f50af21)
recorded the retail milestone in 343.4 s and 24 persisted trial observations
with the estimate in 538.5 s. It failed later, on the outside principal's
document query. The [temporary-field projection](https://app.buildbuddy.io/invocation/b2aa9274-6db2-44f9-9724-a4f677f4287d)
again reported a read timeout.

The source of the trial contrast is the
[fixed extract](../../../../../tests/e2e/SCENARIO.md), SHA-256
`17df82e5083ae0d6faf3c6d9a18dbb189a5a9d02745c557ceb21fa9b9bbd9073`.
The reduced scenario takes the first twelve observations of condition 1
and the first twelve of condition 6. The test process applies Amarth's
DoWhy adapter to the Vision evidence with the treatment-to-outcome graph
provided and refutation simulations disabled. It checks a finite estimate
within 0.01 of the raw difference of means. That difference is −16.60442
units on these 24 records. A separate arithmetic check on the whole
extract, 101 and 104 observations, gives +1.99818 with the registered
normal approximation interval [−3.83105, +7.82741]. Only the smaller
sample ran in this scenario. The sign reversal illustrates why the
reduced integration check cannot support a population effect claim.
The case does not compare the four engines or demonstrate a discovery.

### Updated workspace inventory

The [aggregate test invocation](https://app.buildbuddy.io/invocation/cc9bc89a-ae9b-423d-977a-107d95a6c22a)
disconnected at the one-hour runner limit. It reported 662 passes and
32 labels with no test outcome. Seventeen supplemental batches on the
identical signed tree covered 36 service labels. Four duplicated an
existing pass, 28 added passes and four failed. No label had both
a failure and a pass. The union has **690 passes and four
failures on 694 distinct labels**. Upstream deleted 38 labels and added
nine relative to the earlier 723. There was no successful monolithic
execution. In addition to the catalog, empirical and projection failures
above, [the assistant scenario](https://app.buildbuddy.io/invocation/f43a2fc9-ddc6-469c-bb1b-8aff3b98a9b6)
again failed with 37 completed infer, resolve and sink jobs and a causal
job marked running. Do not equate this timeout with an estimated effect.
The [causal investigation](https://app.buildbuddy.io/invocation/e4334830-8327-469c-a29c-939da410152a),
[conditional heterogeneity](https://app.buildbuddy.io/invocation/f86d41bd-ffeb-4adc-8d13-54a2ead27828)
and [ESKG authority and knowledge pipeline](https://app.buildbuddy.io/invocation/22dc26f8-bd6f-4258-b542-87768fef6aca)
all passed on this tree. These remain separate investigations and grants.

The [assistant control on unmodified main](https://app.buildbuddy.io/invocation/84a4c0fb-8b15-4433-9107-c5c5289d7149)
also expired after the 300-second poll with the same counts and state.
This rules out a need for the new scientific changes to reproduce the
symptom. It does not show a common cause or exclude an additional regression.

## Committed temporal abstentions

A [disposable diagnostic run](https://app.buildbuddy.io/invocation/b26e8b28-183a-4d82-bc82-6e497906454f)
kept the 300-second timeout, command, permissions and inputs. It recorded
bounded changes in the existing command poll on an unsigned diagnostic
tree `f6dd892b122adb817e1622730f7a3ce8f52a7545`. On attempt zero,
25.8 seconds after the first observed row, the durable transaction marker
was visible. At 121.47 seconds the lease appeared expired. No prepared
wire, checkpoint, retry flag or stored diagnostic was observed. The test
still timed out. The marker does not say whether the effect was a success,
failure or abstention. The diagnostic did not read its reason. These are
poll observations, not exact transaction timestamps.

Inspection exposed a contract mismatch. The Python producer already
emits a skipped receipt with `insufficient_temporal_support` if no
complete regular observation window qualifies for PCMCI. The Rust
decoder recognized only cache hits, empty slices and unsupported targets.
Rejecting a committed receipt during recovery can prevent the worker
from staging its terminal response. The
[regression tests](https://app.buildbuddy.io/invocation/4cd0f4bb-6d75-4b4f-97ed-e279d5d29421)
reproduced the invalid result and the missing E2E distinction. On the
[first correction](https://app.buildbuddy.io/invocation/05dffd49-c303-4a8f-9412-de7bcd0d6273)
the four controls passed, as did [the Vision Rust checks](https://app.buildbuddy.io/invocation/c6cb7c52-ba64-4f2d-960c-0590c4550cae).

Independent review then found the converse mismatch. A cache row may
become successful after an earlier command abstained. The
[second failing test](https://app.buildbuddy.io/invocation/74f11943-7b32-45ad-aa9c-6f5e0ac25aca)
showed how the E2E evidence reader could return estimates for that
earlier command. [The corrected test](https://app.buildbuddy.io/invocation/529eff7f-3887-462f-99ae-2b9aa22ce4e1)
checks exact-command and latest-entity reads. An explicit `cache_hit`
can reuse a matching successful row. A temporal abstention cannot.
The reader compares fields and checks receipt presence. It does not
independently authenticate a signature.

Signed fix `0460ecd25079d078a2c4da090783c04074751365` is part of
assembly `6ba841007dafd247b57acbd54792ea35bf00dc83`, tree
`d4e17422b95c31d3fcf82e776d862c21d64d37d8`. It changes six Vision and
test paths. A worker can now checkpoint the specific abstention and
reconstruct the same receipt fields from a committed journal entry
without another estimator dispatch. A scenario requiring temporal links
must still fail on this response. The test stops
on a verified exact-command abstention instead of waiting for a later
success. No data, method, estimand, acceptance assertion or deadline
changed.

### Qualification of the correction

The two [development](https://app.buildbuddy.io/invocation/4c539248-fd18-4263-a642-8882735e70e6)
and [validation](https://app.buildbuddy.io/invocation/1449f85b-3997-4d86-9fdf-d8211186a96a)
replays reproduced all 9,600 decisions, refusals and 86 contrasts on
the corrected tree. Independent review checked 96 artifact entries.
Twelve stable files per cohort remained byte-identical. Manifest SHA-256
values are `9508f76951aa016598f4a7cd8c1d299b805c9c8b3d6fb8cda0f49cee7f1b0627`
and `47ddcbd0e51d574343d42ead4b6ce11cbc971c3ffed397356c57666e3e5412a3`.
The two elapsed times were 124.631 and 242.400 seconds. Corresponding
sums of estimator CPU times were 222.173 and 393.399 seconds, excluding
shared preparation and parent work. Maximum individual wall times were
34.083 and 89.762 seconds. No estimator exceeded its assigned budget.
These controls do not exercise Vision checkpointing.

The [focused set](https://app.buildbuddy.io/invocation/d97e9848-4e62-4856-b224-d09094fb58e8)
returned 42 passes with 4 fresh executions. The
[architecture and typing job](https://app.buildbuddy.io/invocation/6ef47921-ab45-4cc4-88d6-81a72343f8d6)
reported the same 158 existing type errors over 1,303 files, none on
the 218 changed paths. The
[coverage run](https://app.buildbuddy.io/invocation/0b28fcd6-10be-4589-8e9f-14691c26bc03)
returned 622 passing test outcomes including 38 fresh executions.
LCOV SHA-256 is `079baa5087acde5e58166d14a8c91ab08dea2b923e644a8a11e10ce24e10679f`.
The [strict control](https://app.buildbuddy.io/invocation/65ce5115-9f5d-4946-8e10-4e290783922f)
still failed with the same 547 high-complexity scores and 1,582
missing measurements by file and function as before the six-file fix.

The [signed recovery scenario](https://app.buildbuddy.io/invocation/40187a48-8f52-4036-9d6e-b91259f726d1)
again passed with live authorities on the existing Vision journal in
1,193.1 seconds. On the [corrected assistant journey](https://app.buildbuddy.io/invocation/72fc98f2-9e43-4a85-8177-67012ab08218)
the snapshot now shows one completed causal command in addition to the
same three groups of 37 completed jobs. The reader returned the explicit
`insufficient_temporal_support` abstention. **The test still failed.**
It requires one or two lagged links and a root summary per link.
Zero validated effects are allowed. The comparison establishes
an observable terminal abstention on the new run. The older traces never
recorded their receipt reason. It remains unsafe to infer the same cause
for every earlier timeout.

The source scenario sleeps one second before polling for each sink and
its grants. This separates requests without guaranteeing a regular grid
of measured observations. Its generated signal depends on the record
index. That index is not evidence of evenly spaced event times. Zero
eligible windows do not prove an absence of causal structure. Preserve
measurement times and classify the case as unsupported. No interpolation
or replacement of event time with row order was used.

The supporting row count, cadence and finite-value checks precede
window analysis. The trace cannot distinguish them. It stops before the
assistant's causal lineage assertion and does not prove a live crash
recovery of this particular abstention. The controlled worker recovery
test supplies the separate no-redispatch check.

On this assembly, [the catalog](https://app.buildbuddy.io/invocation/9216d86e-efa9-43ea-831d-631d97085a9c)
again failed its package assertion. [The projection](https://app.buildbuddy.io/invocation/326a422e-df49-41e3-a2b6-641869f6b22b)
reported a Pengolo generation failure after two events. The previous
run had exceeded its read deadline. The
[lifecycle trace control](https://app.buildbuddy.io/invocation/78ec7bbd-c7fa-4e3c-8301-7bd3bd9e10f3)
also failed on unexpected Camel route attributes after three noncausal
completions. This is a new adverse observation relative to the preceding
assembly. The modified abstention path was not exercised in that check.
The cause of the unexpected attributes remains unresolved.

The [empirical scenario](https://app.buildbuddy.io/invocation/f16a6311-03ec-46bc-a3ba-5c7a4e5493cb)
again reached the 24-observation estimate check, in 1,060.0 seconds.
It then failed at the outside principal's document query. The operation
reported unavailability or rejection where the scenario expected an empty
list. No unauthorized hit was observed. This does not resolve whether
the service was unavailable or enforcement produced the error. The
limitations of the reduced contrast above still apply.

### Reconciliation of all targets after the correction

The [global runner](https://app.buildbuddy.io/invocation/af667978-7e47-4d96-910d-f21ccad208c4)
reached its one-hour limit. Its [Bazel invocation](https://app.buildbuddy.io/invocation/09fec0e1-24d2-45cf-8cd5-9022f5168714)
returned 661 passes and 33 labels built without a test outcome.
Eighteen supplemental runs on the same tree addressed 37 distinct
labels. Of 29 passes, 26 supplied missing outcomes and three repeated a
pass. Five labels failed. A supplementary run stopped before reporting
the methods scenario, which passed in the global run. Neither Intake
sources target had an outcome in the [original pair](https://app.buildbuddy.io/invocation/89f2612d-bc85-499a-89f1-1bda023f7e86)
before that runner reached the same limit.

Separate [JVM](https://app.buildbuddy.io/invocation/be3a8460-1b33-40df-81a0-713582aa026d)
and [native](https://app.buildbuddy.io/invocation/d7efaba6-8cb8-418b-a688-950d40817e3d)
runs passed in 922.1 and 1,586.6 seconds respectively. All 21 jobs used
the same patch with SHA-256
`34edecf1b3acefe3bc4c239b17b7167ee625cd701715e7a1b4c7792b67b1306b`.
Counting each target once, retaining every failure and never treating a
build as a pass gives **689 passes and five failures on 694 targets**.
No target has both a failure and a pass. These include cached outcomes.
The global invocation did not pass. This result applies to `6ba84100`
and excludes subsequent documentation commits. The scientific acceptance
criterion, authority requirements and strict engineering gates remain open.

## Measurement error, recovered support and wrong decisions

This entry supplements the existing controls without replacing a failed
result. The [prospective primary comparison](../../../../../benchmarks/science/cooperation/DECISION_RESULTS.md)
failed on 200 fresh environments. Reviewing the source before opening
responses improved correct detections under reversed reliability with
both linkage approaches. No incremental solver or safety claim followed.

The [post-disclosure measurement study](../../../../../benchmarks/science/cooperation/MEASUREMENT_RESULTS.md)
used signed assembly `36a76f6e14fda1a9435ee1f846adaa1aa6d7407f`, tree
`59a8e7ce4df243b85d094de0ab2246c6073fe907` over the same upstream
`c345fd7f4982dc25aa1fd5205266506acf365d3b`. The [plan](../../../../../benchmarks/science/cooperation/MEASUREMENT.md)
preceded the new scores. It leaves the original tests and all thresholds
unchanged. No protected family was opened. Every prior exposure, response
and overlapping provider decision was checked. Independent numerical and
decision readers validated all 500 opened commitments and 15,000 outcomes
including abstentions. A test worker under one Linux VM provides controlled
ordering, not an external timestamp authority.

A common measurement reliability across 24 bookings improves Brier versus
one independent reliability per booking by .02339, .02865 and .02555
across the three cohorts. None of the corresponding paired loss intervals
exclude zero. Benefits from GOL field selection overlap with those from the
shared model. The same historical preference helps when source reliability
persists and hurts when it reverses. The new likelihood attenuates that
harm. It cannot confer current validity on an obsolete history.

Changing from original exact LI masses to the entire shared model gains
.02944 in capped loss on the replication panels. The 16 recovered answers
contribute .02668. Every one arose on panels where the true assignment
was independent of the measurements. False links rose from 32 to 165 and
null rejections from two to four of 61. The initial validation had two
wrong-direction rejections in the same ambiguous profile. Better
probabilities do not qualify hard treatment decisions. Keep the entire
measurement diagnostic out of the production graph. The additional
assignment sensitivity module and test are excluded from Amarth wheels.

### Independent checks and assembled replay

The [engineering checks](https://app.buildbuddy.io/invocation/207c9fa5-b1b6-4c0a-a623-8240c64f1e84)
passed for architecture, Gazelle manifest and the gate tests. Python
analysis reported 158 errors across 1,311 files. The count equals the
upstream baseline. There was no reported error on the 233 changed paths.
The strict coverage gap documented above remains open. This comparison
does not establish coverage, mutation adequacy or a clean monorepo.

The [uncached specialist run](https://app.buildbuddy.io/invocation/00311e73-9af9-485f-9394-9a5c36336072)
passed 50 of 52 targets. Two historical controls failed. The cross-platform
pilot discrepancies recur in the same files as on the earlier Linux
replay. All twelve compared outputs matched that earlier Linux run.
The forecast MAE and RMSE differences against the frozen host are below
8e−14. The probe graph gained eight directed pairs including six false
ones. F1 changed from .17778 to .22642 and directed SHD from 36 to 40.
Coolant autonomous MAP@3 changed from .38333 to .35333 and hydraulics
from .17954 to .18360 in the aggregate. Preserve both failed controls.
The separate forward replay reproduced its forecast digest. No inference
about the true river mechanism follows.

* The [inspection comparison](https://github.com/Aeluin-Technologies/Galadril/blob/36a76f6e14fda1a9435ee1f846adaa1aa6d7407f/benchmarks/science/causrca_eval/OPEN_INSPECTION_RESULTS.md)
  reproduced the increase from two to seven wrong unique answers. The
  open family retains five ambiguities, two wrong unique answers and six
  correct ones at 39 readings, but retains 30 false sets against seven.
  The coverage advantage precedes the readings. Neither strategy qualifies.
* The [break screen](https://github.com/Aeluin-Technologies/Galadril/blob/36a76f6e14fda1a9435ee1f846adaa1aa6d7407f/platform/amarth/tests/conditional_break/RESULTS.md)
  reproduced all 3,400 paired decisions after removing timing fields.
  The canonical JSON list with sorted keys has SHA-256
  `320905f5539a815897c6fe65ed677cbd9c9d7112c9a35677f796ac484a67531b`.
  It finds 296 of 1,000 weak reversals while raising 115 alarms in
  2,000 unchanged tapes against a ceiling of 100. All 21 noise-only
  alarms peak after the change, at a median delay of 58 ticks. Here
  conditional variance changes from .8 to 3.2 at fixed lag coefficient.
  Neither that distribution change nor the observed alarm proves a
  causal mechanism change.
* The [mediation replay](https://github.com/Aeluin-Technologies/Galadril/blob/36a76f6e14fda1a9435ee1f846adaa1aa6d7407f/platform/amarth/tests/mediation/RESULTS.md)
  reproduced the four family digests. The 100 exact and 19 near
  cancellation declarations among 100 cases each depend on mediator
  exchangeability. The hidden-cause equivalence control passed.
* The [portfolio](https://github.com/Aeluin-Technologies/Galadril/blob/36a76f6e14fda1a9435ee1f846adaa1aa6d7407f/platform/amarth/tests/portfolio/RESULTS.md)
  spent 896 against 936 credits, found 48 useful challenges against 54
  of 120 and abstained 24 times in each approach. Keep acquisition off.
* The Verus revision test discharged 15 obligations and rejected the
  exclusive-cut mutation. This proof concerns the inclusive cut. It
  does not establish distributed authorization or statistical validity.

### Service admission, restart and withdrawal

The [authority batch](https://app.buildbuddy.io/invocation/5d4b7f51-8527-4e76-9b31-d2c8db0384d3)
passed the ESKG event authority, knowledge lifecycle and knowledge pipeline
scenarios. The [causal investigation](https://app.buildbuddy.io/invocation/930f26fb-d223-408f-a46c-cd6044a7166d)
also passed. These are separate service controls.

A separate two-file diagnostic patch, SHA-256
`fb820bc2f46443a6b51fcb6f89c84e838e5a3ce8165fab2b2e4cc17876f4116c`,
ran on top of the signed assembly at tree
`a97f8794b851ad31c7adab9b6ab3fb629e8513ec`. It changes only the test
for study recovery and its evidence helper. It uses the original study,
grants and timeouts. Neither diagnostic invocation enters the workspace
count. The [first run](https://app.buildbuddy.io/invocation/cc24ab67-9a32-4ccc-88bf-795af299ea01)
failed before publication on observation 15. Fourteen resolutions and
14 sink operations had completed. The failure was reported as unavailable
at the resolve handler. Neither a cause nor an authorization outcome can
be inferred from that interruption.

The [identical repeat](https://app.buildbuddy.io/invocation/ee868ac1-114b-494f-aff0-0bd607dcd018)
passed in 1,363.8 seconds. The owner read the signed study projection and
received the original global snapshot with no changed source on reuse.
Ordinal zero of the nonempty causal source could not be selected for
transfer. The unchanged snapshot survived a Gateway restart. Removing
both fixture relations in SpiceDB denied tenant view, snapshot reuse,
transfer in an open context and restoration. Restoring those relations
returned the full original projection and the checked PostgreSQL fields.
The two new owner denials required a single FORBIDDEN error on the named
field and no result. That public code alone cannot identify the internal
failure path. The historical outsider check does not establish absence
of partial data.

The repeated probe checks the historical Vision study journal. It does
not supply a same-study dossier for mechanism, identification and
estimation signed by independent authorities. The private v2 worker
requires an active study before the first effect. A completed legacy
row cannot be attached retroactively. A current and historical recovery
authority, admission of the same study inside the v2 transaction, and
distributed revocation through actual delivery remain open. No second
Kafka delivery was attempted. Preserve both the failure and the pass.

### Whole-workspace result on the measurement tree

The [runner](https://app.buildbuddy.io/invocation/93347947-1beb-4d5c-b210-c18829aa6805)
reached one hour. Its [Bazel child](https://app.buildbuddy.io/invocation/aedbbedc-1657-4313-8f24-a9026c9f0cb1)
disconnected with 666 passes and 31 BUILT statuses among 697 targets.
Separate supplemental actions used the same tree and patch. Test cache
reuse was permitted in workspace and service batches. Five initial
attempts produced no target verdict because Maven returned HTTP 429 on
locked Quarkus dependencies. The [grouped retry](https://app.buildbuddy.io/invocation/c024fbbe-a1f8-4df3-b4f5-647516fd5133)
recorded four successes and disconnected before the last result.
The [standalone JVM run](https://app.buildbuddy.io/invocation/35fe7194-8dad-4a2a-aa44-7c508663ee2b)
passed. Retaining every failure and counting each target once gives
**693 passes without failure and four adverse results on 697 targets**.
No contradictory verdict remains on this assembly. Earlier native
failures remain adverse on their recorded trees. There is no successful
single workspace invocation.

| Unresolved scenario | Evidence |
|---|---|
| [GOL lifecycle](https://app.buildbuddy.io/invocation/822ce55f-7980-4119-91a9-fded59908727) | The expected catalog still required law.administratif. The observed catalog lacked it. |
| [Pipeline assistant](https://app.buildbuddy.io/invocation/17b7abfb-0e3c-4567-9387-ae2f8018cead) | Explicit insufficient_temporal_support abstention where lagged links were required. No substitution of row order for event time. |
| [Empirical pipeline](https://app.buildbuddy.io/invocation/090a694b-f943-4af0-acf0-4a2bf0cf2e2f) | The prior trial step completed. After retrieval grading the reader query returned a field error instead of an empty page. |
| [Pleading projection](https://app.buildbuddy.io/invocation/e7e22e7c-16bc-4657-9972-3561188adb92) | The temporary projection did not arrive before the deadline. The final observed exception was ReadTimeout. |

The manual specialist failures are separate. No decision threshold,
expected catalog entry, required temporal link or denial contract was
relaxed. Keep the candidate in draft and all unqualified profiles off.

## Assignment reliability and verified selection

The [admission diagnostic](../../../../../benchmarks/science/cooperation/ADMISSION_RESULTS.md)
at `0bdc7200c66060fefe646e8f82942d5b45f7fd27` follows disclosure of
the 500 original environments. Its terms were fixed before computing
the masks and expected risks. All eight arms, controls, refusals and
source challenges remain separate. The original replication failed its
matched primary criterion. The separate prospective result for source
review stands. The diagnostic does not reopen either decision.

* Without purchases, withholding AGEL results below the existing
  agreement threshold loses .01688, .02298 and .01762 in the three
  series. It cannot change an unsupported original into an answer.
  Under the shared measurement model the veto removes both wrong signs
  in validation, but also one correct rejection in replication.
* At six hypothetical checks, the complete pipeline gains .03057
  [+.00885, +.05225] over A in replication. G alone gains .03482.
  At matched field roles and source, adding LI gains .00273
  [−.00056, +.00625]. No interaction has a positive interval in both
  validation and replication. The G × L contrast is negative in
  validation and uncertain in replication. Exact marginalization and
  changing the linkage likelihood answer different questions.
* With stable measurement quality E lowers expected loss from .25271
  to .17264 on the AGL roster. Under reversed reliability E raises it
  from .29595 to .40087. Rechecking the source lowers it to .17442.
  Neither an intervention nor a change of structural mechanism follows.
* Conditional design means agree under all forecasts. Verification
  variance accounts for changes in uncapped MSE at six checks. The
  shared-law change affects both the likelihood and pooling across
  observations. An exact integer audit checked the capped risks and
  moments independently. No confirmation was acquired.

The first signed assembly `65463cfd370a286bbe89dd9ac4ea9acec6ab6a9e`
and assembled replay `80b2ae0181ff541f0e060ec678def4533c5259d1`
agree on every scientific output. The replay tree is
`623b37b478c3bc609d1ca070d505074caa103890` over `c345fd7f4`.
The [development](https://app.buildbuddy.io/invocation/db8acc0e-58ec-442f-9a35-e3f6e0313c09),
[validation](https://app.buildbuddy.io/invocation/cf6541a5-7d01-48c2-b693-b5a8c5189010)
and [replication](https://app.buildbuddy.io/invocation/f07d2d53-3400-4065-bd60-cb51af7fdb74)
controllers took 50.006, 73.329 and 79.795 seconds. Their maximum
individual resident set was 463.84 MiB. Child memory is separate.

### Independent checks and remaining failures

The [assembled specialist run](https://app.buildbuddy.io/invocation/f837fcdc-7bed-4517-9a3c-edfe02b88d65)
has 55 passes and the same two adverse historical pilot replays.
Ten archived targets, including both failures, supplied 44 payloads
per assembly. All were checked. Apart from timing, machine
accounting and temporary paths the results are unchanged. The additional
Probe edges explain a graph discrepancy. The autonomous rankings are
computed before reading that graph. Their MAP@3 differences cannot be
attributed to those edges. Retain the old controls and require the
original per-case rankings, tie blocks and numerical traces for further
attribution.

The industrial policy increasing wrong singletons from two to seven
stays disabled. Retaining alternatives recovers ambiguity but preserves
30 false sets versus seven. The weak-change candidate still has 115
false alarms per 2,000 null series against a limit of 100. Keep mediation
and the portfolio off. The former detects only 19 of 100 near cancellations.
The latter yields 48 useful controls versus 54. The Verus run verifies
15 obligations and rejects its negative control within the bounded model.

### Vision checks before storing a new study

The [Amarth](https://app.buildbuddy.io/invocation/dfcae2e4-06ec-49f7-9cb7-fcfcefe60027)
and [Vision](https://app.buildbuddy.io/invocation/b65db25b-6932-4d66-b43d-bf35f0be4916)
red controls preceded the [five passing targets](https://app.buildbuddy.io/invocation/d52380e2-981c-4950-a223-3f3cf91a300c).
The verifier reconstructs each selected grid and complete-case position
commitment from the admitted window. Matching row counts are insufficient.
The causal reader refuses duplicate names and confidence shadowing.
Study cache generation 21 separates fresh lookups from generation 20.
Reused successes and predecessors are not re-fitted. Agreement with the
projection code does not establish the rows actually used by a provider.

A separate [disposable live comparator](https://app.buildbuddy.io/invocation/c9cf2ad4-d305-4ab5-be14-e284b83b7dd6)
ran on `65463cfd3` plus a scoped test patch, tree
`5e6e7c17343520a2e974fa7fdb0b25ec4e01253f`. It checked 30 ordered
states from the 36-input fixture, the adjusted one-second grid and
its complete positions. It rejected seven perturbed in-memory copies.
The fixture checked checkpoint restoration, tamper and tenant refusals,
Gateway restart, role withdrawal through SpiceDB and restoration of
access without changing the PostgreSQL row. This run used the earlier
study key and its own comparator. It cannot verify the general
implementation on its own.

The [two uninstrumented actions](https://app.buildbuddy.io/invocation/958e98dd-07b3-4d27-a389-0348715793cb)
on `80b2ae01` ran under [this runner](https://app.buildbuddy.io/invocation/97c9ab92-617f-4b32-87af-6dd73f9509b1)
with test caching disabled. The investigation
completed in 698.2 seconds. It required estimates on 30 synthetic
observations within .05 of +1.50 direct, −1.25 indirect and +.25 total,
an ordered total interval, abstention and no estimate on the hidden
graph, and inspection in the browser. The assertions do not measure
interval coverage or prove the underlying mechanism. The separate
authority scenario took 1,323.8 seconds and exercised checkpoint
recovery and permission withdrawal on the signed Vision path.
That study has no numerical accuracy threshold.
The [three authority and lifecycle scenarios](https://app.buildbuddy.io/invocation/c7af5648-904d-40d8-9dc8-11cfca816521)
also passed under [a separate runner](https://app.buildbuddy.io/invocation/012db5c4-a74c-49a1-b2f9-74ec843df618).
The successful `knowledge_lifecycle_test` is separate from the failed
`gol_lifecycle_test` below. The [heterogeneity check](https://app.buildbuddy.io/invocation/0ae8f58c-86e6-437a-a2cb-9790169d6a54)
used 160 units in 32 observations. Its total and interaction assertions
allow .55 around 2 and 3. It also excludes direct, indirect and
counterfactual outputs. These four supplemental results permit test
cache reuse. A signed application cache hit remains possible independently
of the Bazel setting. There is no receipt unifying
those successful service actions into one scientific v2 admission.

A verified mechanism, identification and estimate dossier for this
study must precede the first effect. The historical lease and current
recovery rights, original execution pin, first publication in the
journal transaction, and revocation during delivery remain open.
Do not attach a legacy success retroactively. No production switch.

### Engineering controls

The [assembly checks](https://app.buildbuddy.io/invocation/5b16879a-abac-4d21-ad7e-c3e7b18591db)
report 158 Python errors across 1,316 files, none in the 244 changed
paths. [Main](https://app.buildbuddy.io/invocation/02abc572-6637-4170-93dd-e2b6836381e6)
also has 158 across 1,216 files. The unchanged total alone is insufficient
evidence of diagnostic stability.

[Strict collection on main](https://app.buildbuddy.io/invocation/bd3b5b92-ac7e-472c-ade3-0a277c4e634a)
and [on the assembly](https://app.buildbuddy.io/invocation/3311210d-a42c-468e-9429-ed4571771197)
both fail the engineering gate even though the coverage children pass
585 and 627 targets. Comparing diagnostic logs by path, symbol and
occurrence gives 570 → 547 CRAP blockers and 1,613 → 1,597 missing
measurements. The decrease hides 104 additions to the blocking set.
There are 103 new missing measurements and Gateway Session::prior rises
from a warning to a block at complexity six and zero measured coverage.
Two Vision tests change category from missing to CRAP blocks. Both
were already blocking and are outside the 104 additions. The five paths
changed for selection verification add no strict blocker, but there is
a new warning for `verify_selection` at complexity 13. Five functions in
admission_study.py lack measurements in the standard collection.
The receipts and report hashes are recorded in the runner logs.

The [supplemental collection](https://app.buildbuddy.io/invocation/08d93223-e9ad-4ae0-82fd-974d94e1729c)
retains the standard suite and adds the replay, measurement and admission
development targets. All three added actions ran out of remote storage
while retaining the evidence bytes. The [request through a header](https://app.buildbuddy.io/invocation/ac33c3ed-02a7-4d24-9bec-0a251389e90d)
did not resolve this failure. Neither attempt counts as a scientific
replication or a passing engineering gate. A [development-only
resource overlay](https://app.buildbuddy.io/invocation/30cef661-4f5e-4162-82e5-6921cc9c0871)
set the [test disk property](https://www.buildbuddy.io/docs/rbe-platforms/)
to 12 GB explicitly. All nine additional instrumented actions across the
three attempts stopped with ENOSPC at the same observed output sizes,
3,371,008 bytes for receipts and 31,042,818 bytes for the wire archive.
The actual remote mount limit and whether a reservation applied to it are
unverified. Do not truncate evidence or claim coverage from these runs.

### Service failures and clock evidence

| Scenario | Recorded result on the assembled tree |
|---|---|
| [GOL lifecycle](https://app.buildbuddy.io/invocation/5361647e-27bd-42b8-b672-dc91d8c24298) | The expected catalog still requires law.administratif. The observed one omits it. |
| [Pleading projection](https://app.buildbuddy.io/invocation/527f8375-3ec6-4a97-af09-d3eaad505bcc) | Pengolo generation failed after two events. Earlier timeouts remain separate. |
| [Empirical pipeline](https://app.buildbuddy.io/invocation/4cdd62b6-f8ef-4340-8993-7bced3470106) | The 24 observations and causal estimate completed in 488.8 s. The later scoped document search returned a field error where an empty list was required. The end-to-end assertion failed. |
| [Pipeline assistant](https://app.buildbuddy.io/invocation/bdb9762d-6516-403c-b7bf-8578df4f8217) | The expected lagged links were unavailable. Amarth returned insufficient_temporal_support. |

In a separate [post-skip diagnostic](https://app.buildbuddy.io/invocation/c4683c99-8f64-40d2-984d-97c1196a1e56)
the same assertion **failed**. The disposable patch on `80b2ae01`
had SHA-256 `7addbb830d5da569aa66a6dec2960edff7ea389e081d041ca88a76b5696aedf4`.
It made a single read-only aggregate query after the existing refusal.
All 30 distinct event IDs were inside the main window, in 30 different
seconds. None fell on its right endpoint. There were 29 interior gaps
and 551 absent seconds between the first and last occupied seconds.
The longest run was one second. A complete group requires 30 consecutive
one-second buckets in this case. This geometry is already sufficient to
preclude a qualifying window, even assuming no missing scalar. The
fixture encodes a lag by upload order and measures storage time. Neither
observation establishes a physical one-second lag. The post-skip read
is a later snapshot and cannot reconstruct the exact state at decision
time or explain each earlier failure. No interpolation, relabeling or
relaxation is justified.

### Whole-workspace accounting

The [earlier run](https://app.buildbuddy.io/invocation/24023284-27a4-4323-9c1b-bcc3010417c1)
and the [assembled runner](https://app.buildbuddy.io/invocation/cfd94b18-87f2-484a-a34a-6cc2112f5ca7)
each stopped after one hour. The [assembled Bazel child](https://app.buildbuddy.io/invocation/38e5c75a-bf7e-4526-bd25-807b0e2e5eeb)
disconnected with 668 passes and 31 BUILT statuses among 699 labels.
The earlier tree has its own receipts and the same counts. Neither
run is a complete pass. All 694 original labels and the five additional
labels were checked. No BUILT status receives credit. A recorded failure
overrides any passing result for that label. Workspace and supplemental
batches allowed cache reuse.

A [Quarkus loading attempt](https://app.buildbuddy.io/invocation/0a8b9edc-f3a8-41b2-bb65-937b670d989b)
returned HTTP 429 on Maven dependencies with no target verdict. A
[second batch](https://app.buildbuddy.io/invocation/d1840d41-f1e9-4373-98c7-4df5016528b1)
retained the same five labels and dependency locks. An
[isolated invocation](https://app.buildbuddy.io/invocation/0d6eb8aa-c377-4353-97d8-6003e8c183de)
covers the last JVM intake label separately.
The second batch completed four tests before disconnecting. The
[isolated JVM action](https://app.buildbuddy.io/invocation/d451f3e4-06b4-456d-8f96-27ad694de13a)
passed.

| Receipt scope on 80b2ae01 | Passed without failure | Adverse | Missing verdict |
|---|---:|---:|---:|
| Workspace alone | 668 | 0 | 31 |
| Workspace and disjoint supplemental observations | 693 | 4 | 2 |
| Including the uninstrumented study and isolated JVM action | 695 | 4 | 0 |

The two additional passes are causal_investigation_test and
intake_sources_jvm_test. The receipt inventory SHA-256 is
`4faabb1dc3876b1b20dba1cc2e079a51250a57aacee830b6bf3bf97ceded67c6`.
All 27 parents in this inventory are terminal. No label has conflicting
pass and failure outcomes. The supplementary diagnostic inventory
`959e762d8208fcab2311388a8f4529b5b6f8280e90b57bc5cce80a2e0fd25425`
separately retains 22 earlier or technical actions, including the red
controls and the manual coverage failures. The 627 standard targets
passed under each extended collection. None of the three additional
development targets is a workspace target. Neither the two historical
pilot failures nor the engineering failures are cleared by this accounting.

**Decision.** Leave all candidates in draft. Do not activate the source
policy, identity rule, industrial alternative, change detector, mediation
or adaptive portfolio. Keep the donor family closed. There is no
prospective demonstration of general superiority or approval for
production use.

## Split custody and finite-chain attribution, 29 December 2026

The [split custody check](../../../../../benchmarks/science/cooperation/SEPARATION_RESULTS.md)
used `61f3a9b5413ed40c06d721b519ee380b34ff8844` plus one explicit input
per action. Two linkage actions finished before the
[checkpoint](cooperation-release.json) signed at `ef5ae395`. Both later fit
commands identify the same checkpoint. All 9,600 slots agree with both
historical series, including 1,314 without overlap and 63 ties. The
scores and supported estimates match exactly. The new controller sums
were 219.166 and 327.461 seconds against 99.999 and 207.703 originally.
The execution boundary changed. These observations cannot isolate a
cause for the additional cost. No new environment was opened.

The [finite-chain calculation](../../../../../benchmarks/science/cooperation/FINITE_RESULTS.md)
uses the published T1 summaries of all three series, with no new
provider action. The sensitivity plan at `6aa1eb0c` preserves the old
thresholds and outcomes. In replication the AGEL gain over matched AGE
is +.00281 with exhaustive probabilities, −.00777 averaging over
idealized sampler streams and +.00647 for the original 128 worlds.
Even the E × L interaction on loss changes sign from +.00511 observed
to −.00338 in the idealization. Against A the corresponding complete
pipeline gains remain positive in replication but are negative in
validation. Source review helps both pipelines when reliability reverses.
It also produced more false rejections in development and validation.
The earlier registered decision stands. Neither the finite approximation
nor a new causal method is responsible for a demonstrated advantage.

The standalone evidence archive `Galadril-separation.zip` has 482
checksummed entries and SHA-256
`1719d608bcc2a68ad2f0b56e5ddf0163ac65a13e93f09621b2267de1c156a67f`.
A fresh extraction passed the preflight, retrospective comparisons,
independent kernel, loss, rank and aggregate checks and reproduced the
interactive tables. The archive authenticates no service by itself.
Keep all operational changes disabled and the donor family closed.

### Accounting for the two sources of variation together

This retrospective accounting is recorded after the separate outcomes
above and before crossing them. The original qualification, decision
rules and failure stand. It uses only the three externally pinned inputs
in [FINITE.md](../../../../../benchmarks/science/cooperation/FINITE.md)
and its archived panel file and retained products with SHA-256
`1b9b06ec91f3cd2e786bf4527412f8426db0cf5cd4dc3507c5e4a60cb45f333e`
and `67d7895849a1fc8d0510c393f585fedf54beab0f07d8a56f2ac7468a45beb462`.
No new sample, action, selector, threshold, hypothesis test or interval.

Hold the true assignments, effects, identifier measurements and scores
fixed. For each of the eight arms and two source reviews, cross original
versus idealized finite streams with original versus integrated baseline
responses. Use the same signed Gaussian development and folded Gaussian
validation and replication laws as the
[conditional accounting](../../../../../benchmarks/science/cooperation/RESULTS.md).
Assume independent response and linkage randomness conditional on the
fixed inputs. For each supported mask integrate the original capped error
at its observed group sizes and true exposure imbalance. Keep tie and
empty-group costs at one. Use the same retained weights without
renormalizing, charge no invented outcomes to the omitted mass, and
bound the resulting error by that mass apart from numerical roundoff.
Retain exhaustive probabilities as a separate reference for both
response columns. For a non-L selector all stream columns coincide.

For each panel, cohort and predefined profile, report the four losses,
the seven factorial contrasts and the five existing comparisons of
full versus A, full versus AGE, each source review and LI versus flat
after review. For any gain write its realized value as the sum of

1. the mean under both idealizations,
2. the change from restoring recorded draws alone,
3. the change from restoring recorded responses alone,
4. the remaining difference of differences.

The last term can include cancellation and model discrepancy. It is
not the interaction of two engines. Check against an independent
integration within 1e-9 per row, retaining any discrepancies and
refusing an inconsistent accounting. Separate cohorts throughout.

### What survives both averages?

The accounting signed at `b473451ad41f241c778e48143c50205ebc3aaed2`
resolves an ambiguity between the conditional and finite-stream reports.
The two earlier residuals overlap. They cannot both be subtracted from
the realized gain. At fixed true exposure and effect τ, a supported
grouping with m declared exposures and n controls shifts the estimation
error by −τ(FP/m + FN/n). The reading integrates the capped error at
this shift **before** averaging across the groupings. This preserves
the unit charge on each refusal and the nonlinear loss.

| AGE loss minus AGEL loss | Average over both | Restore draws only, change | Restore responses only, change | Remaining joint term | Observed |
|---|---:|---:|---:|---:|---:|
| Development | −.021512 | −.001177 | +.015914 | −.001080 | −.007856 |
| Validation | −.039412 | +.000094 | −.005056 | −.002320 | −.046694 |
| Replication | −.018280 | +.010437 | +.010510 | +.003799 | +.006467 |

Rounding is applied after summation. The two single-restoration
comparisons on replication are −.007842 and −.007770, reproducing the
previous diagnostics. The complete system beats A descriptively by
+.01136 in the joint average on this cohort, but loses to AGE in every
cohort. Even exhaustive marginals give −.01087, −.03178 and −.00660
relative to AGE on integrated responses. Finite approximation explains
only part of the deficit. The corresponding whole-pipeline comparisons
still confound scoring and use of the partition law.

| Joint average loss gain | Development | Validation | Replication |
|---|---:|---:|---:|
| AGEL versus A | −.00320 | −.01904 | +.01136 |
| G | +.01709 | +.01573 | +.02550 |
| E | +.00103 | −.00475 | −.00112 |
| L | −.02110 | −.02982 | −.01515 |
| G × E | +.00161 | +.00338 | −.00470 |
| G × L | −.00445 | −.01065 | −.00631 |
| E × L | +.00406 | −.00811 | −.00422 |
| G × E × L | −.00086 | −.00083 | +.00853 |
| Source review on AGE | +.01493 | +.02939 | +.03332 |
| Source review on AGEL | +.02308 | +.03593 | +.03987 |
| LI versus flat after review | −.01336 | −.03286 | −.01173 |

G stays positive in all four aggregate readings for each series.
On completely ambiguous panels its mean over both laws is negative
in each series. On replication the E contrast goes from +.07305 on
35 stable panels to −.08740 on 45 stale panels. The E × L contrast
also changes from +.01056 to −.02131. The largest review gains occur
when reliability reverses, +.13822 for AGE and +.17621 for AGEL
on those 45 panels. These are descriptive conditional comparisons.
The mean over modeled randomness cannot extend a deployment claim,
test a new population or replace the failed primary. No positive
interaction is qualified.

The independent fixed-grid integration and the adaptive integration
share the inversion identity and the baseline assumptions. They
agree to 2.92e-15 across all 10,000 rows. Independent successive
differences verified all 216 contrasts within 2.02e-15. All 648
checks against the earlier columns agreed within 2.23e-16.
For one integrated-sampler cell the omitted-mass allowance is below
1e-10 per arm and 3.95e-10 per linear contrast, excluding quadrature
and floating-point effects. Differences of two such cells can use
twice the respective allowance. The calculation still presumes a
successful hypothetical fit when supported. No new fits were run.

The independently reviewed companion `Galadril-incertitudes.zip`
has SHA-256 `3e74a59deda295df2d92bf97b6fb8ef8734065a7063e3b494fc7ccba2135a1f3`.
A clean reproduction verified 42 input digests and rebuilt seven
identical outputs. The 396 cohort and profile rows have SHA-256
`3b0cb971fd852a44ee60f2a383ebc87b2310c075e4e428e4f51adcabda391deb`.

### Live service assertions on the assembled tree

BuildBuddy used signed revision
`5ffb5b34134ecc4c57fe0d7b214e96da505859b1`, tree
`29c06bc969b483abd82b1f59f1f081e9449d61a0`, against
`c345fd7f4982dc25aa1fd5205266506acf365d3b`. The transport patch
SHA-256 was
`1d9278fecf6901ce5227e488aba5d3a184c37dc28538931bc6cb3cbfb4abfaa7`.
The [study pair](https://app.buildbuddy.io/invocation/a82e73be-bf89-47ed-ac5c-73cdd472f326)
disabled Bazel test-result reuse. Supplementary service commands
allow automatic result reuse. The scenario clocks below exclude
preparation but include communication and waits. The study inputs
are synthetic. The numerical targets describe assertions, without
archived estimates available for independent rescoring here.

| Check | Scenario seconds | Observation |
|---|---:|---|
| Adjusted study | 543.60 | On 30 observations, direct, indirect and total estimates were within .05 of +1.50, −1.25 and +.25. A hidden-cause case abstained. Another authenticated actor could not reuse the snapshot. |
| Study recovery | 268.25 | The Vision resolution handler reported unavailability after ten completed resolutions, before causal execution, restart or withdrawal. The failing operation and internal cause cannot be uniquely identified from these counters. |
| [Heterogeneous effects](https://app.buildbuddy.io/invocation/732b0cac-155c-4e44-912e-71c4cb6d2b61) | 908.46 | The supplied graph and 160 rows used the DoWhy and LinearDML path. Total and slope had to be within .55 of 2 and 3. Coverage was not assessed. |
| [Decision discovery](https://app.buildbuddy.io/invocation/8e95a7f8-f043-4338-9fc6-9219c21caad7) | 81.74 | Opposing node effects cancel. Both cohorts use the same assignment of effects to detected nodes. Revision and miscalibration assertions passed. |
| [Distribution shift](https://app.buildbuddy.io/invocation/97a1aa35-52da-4688-a871-f035e4390c8a) | 163.16 | Two findings opened, resolved and reopened. This does not establish mechanism discovery, unknown break location or false-alarm control. |
| [Scenario methods](https://app.buildbuddy.io/invocation/434e2a94-1d9f-43ee-afc8-44d779ce817b) | 91.89 | Intervention and queue simulation kept distinct labels. A pilot missing an outcome abstained. |
| [Partition inference](https://app.buildbuddy.io/invocation/8e95a7f8-f043-4338-9fc6-9219c21caad7) | 81.84 | Aggregation across overlapping groups preserved the declared lineage and access checks. No LI-ESKG posterior was evaluated. |

The [three authority scenarios](https://app.buildbuddy.io/invocation/df923286-1da9-4235-96d9-f9f9813a4c05)
passed. They cover event correction and visibility, an explicitly
reviewed activation with a duplicate submission, and withdrawal of
access to a saved proof and a completed temporary answer. The second
authorization refusal in one publication control uses a callback.
The [authentication and policy controls](https://app.buildbuddy.io/invocation/30098335-f3ef-4e8f-92bc-93591c9100f2)
exercise tenant routing, expiry and administrator withdrawal. The
previous [worker recovery success](https://app.buildbuddy.io/invocation/958e98dd-07b3-4d27-a389-0348715793cb)
belongs to a different tree. None establishes withdrawal for a
specific previously admitted study reader while preserving membership.
The Vision study and v2 authority examples still concern distinct
dossiers. Same-study independent admission, fencing of delivery in
flight and transitive revocation remain open.

The [empirical smoke](https://app.buildbuddy.io/invocation/fb781838-15d1-484a-b667-d8f39b5e75c7)
passed in 2,114.14 scenario seconds, 2,795.55 including preparation. It
checked a 24-record contrast on a supplied graph with Amarth and DoWhy
in the test process. The renewed reader initially received a refusal.
Public clearance alone was insufficient. Adding four SpiceDB library
relations admitted the query with no foreign hits. Removing Public
restored denial, reinstating it yielded an empty page again and removing
the library grants restored denial. Owner checks and the retail identity
map and state and embedding counts passed. These comparisons do not
establish unchanged event properties. Library reads imply resource
transfer here, without write access. Clearances were direct disposable
SQL fixtures. The earlier [startup failure](https://app.buildbuddy.io/invocation/4fe903a0-a3ff-45b4-a5f4-67c30c13f201)
on a different tree never exercised that reader. Adding ESKG to
HippoRAG 2 changed recall at five from .6250 to .6667 on eight queries,
one additional relevant retrieval out of 24 opportunities. No improvement
in downstream causal decisions is established by this check.

### Joint verification on 5ffb5b34134ecc4c57fe0d7b214e96da505859b1

The [full workspace](https://app.buildbuddy.io/invocation/a1b75818-603b-4ae1-ac92-9162b8f4fff5)
lost its runner after an hour. Of 702 targets, 671 had passed and
31 had only built. With supplementary service evidence on the same
source, 698 passed, three failed (ontology lifecycle, assistant and
pleading projection), and the JVM source scenario still lacked a
verdict at the end of the [Quarkus group](https://app.buildbuddy.io/invocation/ced18afd-1c69-4712-ab23-7de9d4e74db1).
Only that missing verdict was requested again. No manual investigation
is counted towards the workspace. A later receipt cannot turn this
into a successful workspace command.

The [specialist run](https://app.buildbuddy.io/invocation/45cd1fc2-1d20-49ab-8c3d-633c7443d742)
passed 59/61. Both earlier adverse reference checks remain.
[Engineering checks](https://app.buildbuddy.io/invocation/60cc2310-e21c-4127-91cc-d9e2b91ba795)
retained 158 existing BasedPyright diagnostics, with none in the changed
files. The [coverage tests](https://app.buildbuddy.io/invocation/d3135560-97e9-4c17-b8bc-8fce1031e9ee)
passed 630/630 but the [gate](https://app.buildbuddy.io/invocation/e035c0e7-a041-451a-9206-067779291ada)
failed with 547 CRAP blockers and 1,595 missing entries. Relative to
main, 102 strict findings appeared and 143 departed. No waiver.

Reproduction archives (SHA-256) for the phase separation and the
conditional decomposition, respectively, are
`1719d608bcc2a68ad2f0b56e5ddf0163ac65a13e93f09621b2267de1c156a67f`
and `3e74a59deda295df2d92bf97b6fb8ef8734065a7063e3b494fc7ccba2135a1f3`.
No production path or benchmark protocol changed.

## Closing the paired policy study

The last JVM service supplement on `5ffb5b34134ecc4c57fe0d7b214e96da505859b1`
[passed](https://app.buildbuddy.io/invocation/f7024006-bcbb-421a-801d-05478e0cf663).
The sealed multi-invocation inventory counts 699 passed and three adverse
outcomes among 702 workspace labels. The original workspace did not
complete successfully. The joint and technical receipts have SHA-256
`f9fa8aac3eeaecbad414289730cfd103763409796d4616a965423d4a656f47b5`
and `df020359505e7d7cd3d14ab4b6e9990156c53f443561ccc19afc69975320622e`.

The [paired results](../../../../../benchmarks/science/cooperation/ADAPTIVE_RESULTS.md)
close a different, single-use study of uncertain assignment in 4,000
environments. [The seven releases](paired-openings.json) preserve the
phase order. Two comparisons cleared .02 against the fixed historical
rule. Their one-sided lower bounds were .053775 and .038473. Both
candidates missed coverage and the adaptive candidate also fell below
the calibration band for false declarations. Neither historical odds
after current audit nor the incremental LI contribution cleared the
margin. Better linkage calibration still increased capped effect loss.
The apparent benefit concentrates in an audited reversal of source
reliability. No memory of structural mechanisms was tested here.
The policy family is closed. No activation or new holdout is justified.

## Structural memory qualification

The [structural audit and fixed comparison](../../../../../benchmarks/science/causal_memory/README.md)
separate missing information from delivery of the same reviewed evidence.
The signed [protocol](../../../../../benchmarks/science/causal_memory/PROTOCOL.md)
at `1fb74cf5e80c333cde14ab0bbb6196f15b86450a` preceded the comparison.
The [assembled checks](https://app.buildbuddy.io/invocation/0c3e03d7-c2d2-4f95-8251-63e68f6525fd)
and an independent field-by-field reconstruction agree on 19 fixed packets.

On thirteen single questions, the unaided rule returned no point effects.
Both informed routes returned the same four correct effects, one incorrect
effect and eight abstentions. In two observationally indistinguishable
worlds the same imported arrow led to an estimate of 1 in both, although
one true total was 2. A local objection to an inferred arrow restores
the original class. There is no evidence for journal superiority over
the matched table. On six consecutive releases, each informed route
reused three unaffected projections and discarded both memos on denial.
The peer rebuilds the journal. This does not show distributed invalidation
or lower total cost. No new method or permission is enabled in production.
