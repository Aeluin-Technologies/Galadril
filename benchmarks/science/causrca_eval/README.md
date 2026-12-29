# causRCA private scoring and offline controls

Keep this package outside model images, tenant mounts and transport payloads.
The scorer is trusted. The two fixed unsupervised controls reproduce the
full-channel protocol in [causRCA d932ab7](https://github.com/causalgraph/causRCA/tree/d932ab7ad91abe889b67e4d87186d0fccec7fbc1).
They do no fitting or tuning. Their scores describe the reference methods
alone. They carry no evidence of delivery, isolation between Galadril tenants,
or performance by Amarth.

## Reproduction

From the repository root, use the locked uv environment and a verified
[Zenodo archive](../causrca/lock.json) under a private directory in
`/private/tmp` for both ranking and graph grading. Use a regular file and
a direct path without symlinks or parent steps. The ranking command
requires macOS with sandbox-exec. Keep
the only copies of the archive and evaluator data in the denied directories.
The runner fails if a process under the inference profile can open the archive.

```sh
bash benchmarks/science/causrca_eval/official.sh "$ARCHIVE" > /tmp/causrca-scores.jsonl
diff -u benchmarks/science/causrca_eval/baseline.jsonl /tmp/causrca-scores.jsonl
```

[official.sh](official.sh) checks SHA-256 before assembling a temporary
runner from reviewed upstream definitions. The selected line ranges
retain the [two model implementations](https://github.com/causalgraph/causRCA/blob/d932ab7ad91abe889b67e4d87186d0fccec7fbc1/src/causrca/rca_models/unsupervised_rca_models.py#L48-L222),
CSV loader, last-state helper, [hit and MAP helpers](https://github.com/causalgraph/causRCA/blob/d932ab7ad91abe889b67e4d87186d0fccec7fbc1/eval/rca/helpers_rca_eval.py#L214-L292)
and gCastle 1.0.4 MetricsDAG. Upstream imports unrelated to these methods,
including training code and launchers, are omitted. Changing a pin requires
reviewing these ranges again. The runner needs curl, shasum and unzip.

For each model, system and partition a separate read-only process consumes
anonymous CSV files in a private directory. Each source row through the
inclusive diagnosis cutoff retains its time, value and type. Padded channel
aliases preserve lexical grouping order. The worker passes the last observed
timestamp to the upstream last-state filter. The autonomous model receives
only event streams. The expert model also receives the 104 edges of the full
expert graph. On this release the CSV edge set agreed exactly with the GML
edge set for the full graph and all three subsystems.

The [profile](inference.sb) denies network access, writes and reads from
the source archive tree, temporary files, external volumes and benchmark
tree, with a read exception for this worker's projection. Each worker gets
an empty environment and isolated Python. A separate probe runs under the
same profile and must fail opening the actual archive with PermissionError.
This is a scoped guard for these reviewed local programs. System files and
Python dependencies remain readable. It does not sandbox arbitrary workloads
or qualify production isolation. Only the scorer reads manipulatedVars after
predictions have been frozen.

## Measured controls

[Aggregate results](baseline.jsonl) cover all 100 digital twin runs and
the separately reported held-out scenarios from [the split](../causrca/README.md).
The full cohort includes the test subset. Comparing the two as independent
samples would be invalid. The effective unit for generalization is a scenario.
Each held-out slice contains a single scenario. No confidence interval over
independent scenarios or generalization claim follows from these slices.

| System | Runs | Autonomous Prec@1 | Expert Prec@1 | Held-out runs | Autonomous test Prec@1 | Expert test Prec@1 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Coolant | 25 | 0.0800 | 0.9600 | 6 | 0 | 0.8333 |
| Hydraulics | 41 | 0.0244 | 0.7317 | 3 | 0 | 0.6667 |
| Probe | 34 | 0 | 0.4706 | 5 | 0 | 0 |

For m manipulated variables the upstream Prec@k credits a run only when
all m appear within the first m + k − 1 ranks. Average precision uses just
the first k ranks with denominator min(m,k). For two true causes ranked
first and third, Prec@1 is zero and AP@1 is one. An abstention counts as
a missed run for Prec and drops out of MAP. No abstentions occurred.
The scorer checks both metrics against independent code at k in 1, 3, 5.

All six full-cohort metrics matched the [published CSV](https://github.com/causalgraph/causRCA/blob/d932ab7ad91abe889b67e4d87186d0fccec7fbc1/eval/rca/results/unsupervised_results.csv)
within a relative tolerance of 1e-9 for all expert runs and autonomous probe.
Autonomous coolant Prec@1 was 0.08 versus 0.04 published. Autonomous
hydraulics MAP@3 was 0.17954 versus 0.18360 published. The cause remains
unresolved. Tied event times, sorting and environment differences deserve
checking before claiming equality. The measured runtime used CPython
3.13.15, NumPy 2.5.4, pandas 3.1.0 and NetworkX 3.7 on macOS arm64.

## Discovery

Supply a frozen directed binary graph over the full predeclared channel
universe, including isolated nodes. Record any transformation from a lagged
graph separately. The scorer induces the full reference graph on this universe
and orders both matrices identically, as in [cd_eval.py](https://github.com/causalgraph/causRCA/blob/d932ab7ad91abe889b67e4d87186d0fccec7fbc1/eval/cd/cd_eval.py#L364-L378).
gCastle treats reciprocal predictions as undirected, counts reversals once
for SHD and can return undefined precision or F1. Undefined values become
JSON null. A reference with no edges is rejected.

This hand-authored control contains one correct and one reversed edge.
It returned SHD 1, precision 0.5, recall 0.5 and F1 0.5. It tests the scorer
only. Never use these reference-informed channel choices for discovery.

```sh
printf '%s\n' '{"channels":["x5","x4","x11","x10"],"edges":[["x5","x4"],["x10","x11"]]}' |
  bash benchmarks/science/causrca_eval/official.sh "$ARCHIVE" --graph
```

## Retrospective industrial diagnosis

Run the following explicit targets on the BuildBuddy remote runner. Keep
the pilot's pinned Zenodo archive, reviewed upstream tools and network
boundaries. Only the acquisition actions require external access.

```sh
bazel test --config=ci --config=ci-test --nocache_test_results \
  --spawn_strategy=remote --strategy=Genrule=remote --noremote_local_fallback \
  //benchmarks/science/causrca_eval:investigation_test \
  //benchmarks/science/causrca_eval:industry_replay
```

This is a regression on three exposed scenarios. Coolant 35 contributes six
runs, hydraulics 20 three, and probe 7 five. Each is a hardware-in-the-loop
fault simulation. The 170 real normal recordings do not supply treated
controls. No parameters or channel choices are fitted. The independent
historical Amarth residual controls remain at zero rankings in 14 cases
each. Nine prefixes lacked required inputs. The other five failed rank or
scale checks. Keep the two upstream discrepancies above and the
[historical gates](../../../docs/src/science/amarth/qualification.md)
regardless of the current ranking results.

1. The existing official workers freeze autonomous recency and expert
   priority in separate actions. The second method has extra information.
   The anonymous prefixes end at the supplied inclusive diagnosis time.
   Batch IDs 2, 5 and 8 select the exposed test slices. Their expert
   counterparts are nine batches later. The order within each batch is
   the source order, including upstream tie handling. The Linux worker
   wraps each original ranking in a record with its case name, prior mode,
   SHA-256 of the CSV prefix, and SHA-256 of the fixed-width prefix digest
   followed by the ranking bytes. The local historical runner still prints
   the raw ranking. Linux never falls back to the unbound format.
2. The offline `freeze_diagnoses` action consumes only these six ranking
   files and 14 anonymous CSV prefixes. It preserves the complete rankings
   separately. Each top-three lead proposes that a disturbance began on
   that channel. Record the first departure from its first observed value.
   A missing channel, a channel with no observed change, two tied updates
   and a measured difference in publication times are separate outcomes.
   Neither a difference from the initial state nor the OPC UA clock
   identifies an anomaly or physical ordering. No silent rank correction,
   averaging or causal probability is applied.
3. Contrast the first two leads against an upstream common command and a
   telemetry fault. Obtain synchronized command logs, independent physical
   measurements and a matched normal cycle. A common earlier command would
   challenge both initiating-channel explanations. A log-only deviation
   would challenge a physical disturbance. These are prospective tests.
   No such observations are imputed. Estimating a repair effect on recurrence
   would require a defined repair, comparison strategy, assignment model
   and follow-up. Every effect field is constrained to null.
4. The private grader checks the complete cohort and regenerates each
   prefix against the pinned archive before reading manipulated variables.
   It verifies each worker record independently against the regenerated
   prefix and reconstructs both diagnoses for exact comparison. Permuting
   both modes together still fails. These checks cover accidental substitutions
   in a trusted action graph. They do not authenticate a malicious worker.
   It archives `diagnoses.jsonl` with prefix and response digests,
   `grades.jsonl` with the scenario and run for each mode and cutoff, and
   `recovery.json` with group counts and reference metrics. Keep these
   artifacts private. Top-k counts any true cause among the first k.
   All-hit requires the entire true set within k. Report both alongside
   the distinct official metrics above. Abstentions miss both recovery
   criteria. Only official MAP omits them.

Success of the test means that the regression was scored. The descriptive
Top-1 and Top-3 thresholds require 9 and 12 hits out of 14 respectively
per method. They confer no holdout qualification, including when met.
One scenario per subsystem cannot separate subsystem, noise and scenario
effects. The diagnosis horizon is supplied, so detection latency and false
alarms per hour remain unmeasured. No ESKG persistence, intervention,
production authorization or Vision integration is exercised.

## Which single channel should an independent inspector check?

The offline `industry_replay` also evaluates a conditional diagnostic question
on the same 14 exposed prefixes. Each active alarm supplies the set of its
direct non-alarm predecessors in the full expert graph. Include predecessors
without a current reading. Retain every inclusion-minimal set of up to three
channels that intersects every such set. The bound fixes the hypothesis
class before grading. A shared parent can explain two alarms alone while a
pair of other parents remains a distinct rival. Larger redundant supersets
do not qualify. This applies the hitting-set construction from
[Reiter (1987)](https://doi.org/10.1016/0004-3702(87)90062-2) under an
explicit assumption that each active alarm has a manipulated direct parent.
The graph alone cannot establish that assumption. Common upstream commands,
telemetry errors, omitted edges and nonminimal faults may violate it.

For each candidate inspection, split the rivals according to whether the
channel belongs to the fault set. Choose a channel minimizing the larger
branch, as in [generalized binary search](https://arxiv.org/abs/0910.4397).
This optimizes one equal-cost, error-free binary inspection. Keep every tie
and use the first lexicographic alias for deterministic evaluation. Conflicting
final alarm states at a tied publication time, no active alarm, an uncovered
alarm, a cover beyond budget and a unique cover all withhold a check. A unique
cover still depends on the assumptions. No timing comparison, probability,
repair decision or intervention follows.

The networkless `freeze_checks` action receives only anonymous expert test
prefixes and edges. It writes `checks.jsonl` with prefix and canonical graph
digests, status, rivals and tied inspections. The grader independently
regenerates all inputs from the pinned release and requires exact plan replay
before opening the manipulated sets. The same planner runs on both sides.
This detects substitutions under trusted execution. The independent small
graph oracle in `investigation_test` enumerates Cartesian choices instead
of replaying the planner.

Compare no inspection, inspecting the first official expert lead and the
minimax policy. Use the same family of rivals in all three. The private
grader simulates a perfect answer from the manipulated set. No actual
instrument was queried. Keep `check_grades.jsonl` and `check_summary.json`
private alongside the previous artifacts. Count exact fault sets retained,
mean per-run fraction of manipulated channels represented, false rivals
remaining, empty families, inspections and the sum of worst branch sizes.
Empty families contribute zero recall and zero exact hits. A reduction in
false rivals can therefore accompany total loss of support. Evaluate these
figures together and keep the original ranking metrics separate.

The exact-set measure is model coverage. A truthful answer can never remove
the true set when it was initially represented. For that reason a secondary
review requested two more outcomes, a surviving singleton equal to truth
and a surviving singleton different from truth. Both use all 14 cases as
their denominator. A correct singleton can predate an inspection. Compare
against the no-inspection arm to determine what changed. A policy may
abstain and leave its one-inspection allowance unused.

### Input compatibility and model limits

The [initial replay](https://app.buildbuddy.io/invocation/bda39fb5-a6fd-4d36-8389-b1c3d24fe955)
refused the expert graph before grading. The first adapter had imposed a
simple-graph requirement on the published edge rows. The revised adapter
validates every endpoint and commits to the complete sorted multiset.
It reports repeated rows and self-loops in each plan. Each alarm's set of
direct non-alarm parents counts a repeated predecessor once. A self-loop
cannot connect a non-alarm parent to an alarm. The official graph input,
rankings and grading conventions are unchanged.

### Measured minimal-cover regression

[BuildBuddy](https://app.buildbuddy.io/invocation/6b372e3c-d80b-4b46-9fe2-857c4597c425)
ran the executable changes from `dee85dcd610734f04be6ffb71b96ac0bae992a02`
in combined tree `dda45b40f12c052f81c246c2bf4c20cd61214d7c`. Both
`investigation_test` and `industry_replay` passed. The full graph contained
104 rows with two repetitions and no self-loops. Official autonomous
Top-1/Top-3 any-hit stayed at 3/14 and 6/14. Expert any-hit stayed at 8/14
and 13/14. These rankings and the simulated inspections answer different
questions.

| Policy across 14 runs | Checks | Exact set retained | Mean channel recall | Sum of worst branch sizes | False rivals | Empty | Unique correct | Unique wrong |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| No check | 0 | 6 | 92.86% | 28 | 22 | 1 | 6 | 2 |
| Expert first lead | 14 | 6 | 78.57% | 24 | 13 | 3 | 6 | 1 |
| Minimax | 5 | 6 | 75.00% | 23 | 7 | 1 | 6 | 7 |

**Reject automatic diagnosis.** Minimax inspected only the five probe runs.
Before inspection every manipulated probe channel occurred in some rival,
but the joint truth appeared in none. The simulated check reduced 20 false
rivals to five, leaving a uniquely wrong answer on every probe run. Even an
error-free inspection cannot repair a missing hypothesis. The other nine
cases supplied one empty family and eight singletons with two wrong. No
policy increased uniquely correct outcomes. The supplied diagnosis horizon,
three exposed scenarios and simulated answers preclude a field performance
claim or an estimate of inspection reliability.

### Exploratory sensitivity to minimality

After recording the primary failures in `06ce074b84a6d7471c71b7c83381c3965cd1ac4a`,
we tested one alternative assumption on the same exposed cases. A manipulated
channel may be redundant for explaining the alarm pattern. Keep every cover
of at most three distinct non-alarm direct parents of active alarms. Every
finite cover contains a minimal one. Generate supersets within that parent
universe, then deduplicate. A channel associated only with an inactive alarm
cannot enter the set. No ground truth expands the graph.

The same networkless action freezes the second profile in
`sensitivity.jsonl`. Replay exactly the original inspections, including
the decision to skip a check. Minimax continues to refer to the primary
profile. The broader profile can remain unresolved even before requesting
an inspection. Verify every plan and the equality of inspection choices
before opening the manipulated sets. Keep `sensitivity_grades.jsonl` and
`sensitivity_summary.json` private alongside the original results. The
number of possible sets can rise to the sum of the first three positive
binomial coefficients for the candidate count. The profile keeps the
same inspection budget while increasing enumeration and storage costs.
No automatic diagnosis follows, even with one surviving set. Independent
support for the hypothesis family remains necessary.

[BuildBuddy replay](https://app.buildbuddy.io/invocation/506124f6-85b1-45c7-917d-fbd91c3b1610)
used the executable changes from `79a7286449dfd4b15e1b210281346fa0bf4e529e`
in combined tree `f9155af2e16353c827e66a9078af8b681e2e6ceb`. The 12 original
inspection summaries, four Top-k counts and graph inventory matched the
primary replay. All 14 graph and prefix commitments and 42 policy choices
matched across the two profiles.

| Broader model across 14 runs | Checks | Exact set retained | Mean channel recall | Sum of worst branch sizes | False rivals | Empty | Unique correct | Unique wrong |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| No check | 0 | 10 | 92.86% | 74 | 64 | 1 | 6 | 2 |
| Expert first lead | 14 | 10 | 78.57% | 46 | 25 | 3 | 6 | 1 |
| Original minimax check | 5 | 10 | 92.86% | 42 | 30 | 1 | 6 | 2 |

All five incorrect probe singletons became unresolved. Four now contained
the true joint fault set. One still lacked it despite full channel recall.
At fixed inspection choices, dropping minimality recovered four candidate
sets while increasing the total number of false rivals from 7 to 30. The
number of uniquely correct sets stayed at six. Two incorrect singletons
remained outside the probe scenario. Withhold a mechanism claim even when
the surviving explanation appears unique. A separate assignment record,
independent physical measurements and validation of the alarm model would
be required to proceed. These five probe cases share one exposed scenario.
They cannot establish a statistically generalizable improvement.

The private summary SHA-256 digests are
`1507159bc2c91bdbad011294162c3af8983e8b284c2026bc48f1276c27b0a4b1`
for `check_summary.json` and
`9a9da2e23e9568fd2499c6d89c8d077be61eee348e3ee7b77dbf88ce58d47e3a`
for `sensitivity_summary.json`. The pinned upstream ranking and deterministic
alias order require no additional random seed.

## Imperfect inspections

The separate [open inspection protocol](OPEN_INSPECTION.md) and
[results](OPEN_INSPECTION_RESULTS.md) preserve both controls above, compare
matched noisy readings and keep omitted mechanisms visible. Two incorrect
readings out of three overturned all 13 supported membership determinations.
