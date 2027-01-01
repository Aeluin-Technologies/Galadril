# Where industrial ranking errors remain

**The probe and hydraulics need different evidence.** Every manipulated
probe channel was already in the autonomous ranking. Even with graph
advice for every test case, the first lead was wrong on all five probe runs.
One hydraulic run lacked at least one manipulated channel altogether.
No reordering can recover that full set. These are findings on a single
[hardware-in-the-loop benchmark](https://doi.org/10.5281/zenodo.15876410)
with injected faults, known cutoffs and previously exposed results.

This [locked audit](OPPORTUNITY.md) reproduces the [earlier score file](TRIAGE_RESULTS.md)
byte for byte. It preserves the official workers, input commitments,
forecast, ranking and acquisition rule. The new ceilings use evaluation
truth in the grader only. They are **unavailable at diagnosis time**.

## Allocation at seven reviews

Keep the original graph-informed ranking G fixed. At **test** the sealed
allocation beats uniform by 0.054762 MAP@3. The shift in subsystem mix
accounts for +0.061429 and the remaining within-system change is −0.006667.
A better ordering of the same alarm-count strata could add at most
**1/120 = 0.008333** over the sealed rule at the same subsystem counts.
All of this difference is in probe. Even its best individual allocation
only reaches 0.023333 on probe at this mix, below 0.066667 with uniform
allocation across the whole batch. The allocator reserves at most one
probe seat and none in 30% of its test draws.

Distinguishing individual gains within each stratum could add a further
**197/2880 = 0.068403** in hindsight. Coolant accounts for 176/197 of
that difference, hydraulics 21/197 and probe zero. On **validation** the
corresponding increments are 1/144 and 59/1232. The latter is entirely
in coolant. This locates variation in potential benefit. It does not show
that a pre-consultation feature predicts that variation.

| Split | Uniform | Sealed | Best stratum order | Best individuals | Global hindsight |
| --- | ---: | ---: | ---: | ---: | ---: |
| Validation | 0.559524 | 0.587302 | 0.594246 | 0.642136 | 0.666667 |
| Test | 0.398810 | 0.453571 | 0.461905 | 0.530308 | 0.559524 |

The global hindsight control in the original study may reallocate calls
between systems and spend less than the cap. Here it uses seven in each
split. The two middle ceilings above preserve the exact integer counts
in each draw. Numbers below are expected MAP@3, higher is better.
Calls are expected counts under the sealed allocation. Uniform samples
across the whole batch. Same mix randomizes within each system at its
realized count. Stratum and individual require foreknowledge.

| Split | System | n | Calls | Uniform | Same mix | Sealed | Stratum | Individual |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| validation | all | 14 | 7 | 0.559524 | 0.591931 | 0.587302 | 0.594246 | 0.642136 |
| validation | coolant | 6 | 7/2 | 0.652778 | 0.710648 | 0.710648 | 0.710648 | 0.822391 |
| validation | hydraulics | 5 | 35/12 | 0.750000 | 0.791667 | 0.791667 | 0.791667 | 0.791667 |
| validation | probe | 3 | 7/12 | 0.055556 | 0.021605 | 0 | 0.032407 | 0.032407 |
| test | all | 14 | 7 | 0.398810 | 0.460238 | 0.453571 | 0.461905 | 0.530308 |
| test | coolant | 6 | 21/5 | 0.625000 | 0.741667 | 0.741667 | 0.741667 | 0.884259 |
| test | hydraulics | 3 | 21/10 | 0.500000 | 0.633333 | 0.633333 | 0.633333 | 0.667361 |
| test | probe | 5 | 7/10 | 0.066667 | 0.018667 | 0 | 0.023333 | 0.023333 |

### Why condition on integer counts?

The sealed lottery draws r seats uniformly without replacement among t
tied cases after deterministic purchases. Among s of those tied cases in
one subsystem, the chance of k seats is
`choose(s, k) choose(t − s, r − k) / choose(t, r)`. Add the deterministic
seats in that subsystem. At each count, fill seats by decreasing realized
gain or by decreasing within-system stratum mean. Exchanging a lower gain
for a higher one proves sharpness for additive utility at that count,
including forced negative seats. The same argument applies to uniform
sampling inside a stratum, since each seat has its stratum's mean gain.
This is the loss-difference principle of [Okati et al.](https://papers.neurips.cc/paper_files/paper/2021/hash/4c4c937b67cc8d785cea1e42ccea185c-Abstract.html)
used here for a diagnostic bound.

Average these optima over counts. Linearity does not require independent
subsystems. Two tied pairs sharing two seats illustrate the distinction.
With gains (1, 0) in just one pair and zeros in the other, the expected
best total is 5/6. Optimizing at the mean of one seat per pair gives 1,
which overstates what is attainable. The [independent enumerator](opportunity_oracle.py)
checks all three totals per subsystem by literal subsets of each size
and all boundary draws. Marginals from a different design would not
justify this law.

## Ranking when all 14 cases receive advice

This question has **a different budget**. Do not add these differences
to the seven-review allocation gains.

A is the official autonomous ranking, G promotes every already ranked
direct parent of an active alarm and P is the original official expert
control. U promotes just the manipulated direct parents already present,
keeping the original order within both groups. V moves all present hits
first, also stably. The Missing column counts records where at least one
manipulated channel is absent from A. The last three score columns
partition the shortfall from perfect AP.

| Split | System | A | G | P | U | V | U − G | V − U | 1 − V | Missing |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| validation | all | 0.309524 | 0.809524 | 0.809524 | 1 | 1 | 0.190476 | 0 | 0 | 0 |
| validation | coolant | 0.305556 | 1 | 1 | 1 | 1 | 0 | 0 | 0 | 0 |
| validation | hydraulics | 0.500000 | 1 | 1 | 1 | 1 | 0 | 0 | 0 | 0 |
| validation | probe | 0 | 0.111111 | 0.111111 | 1 | 1 | 0.888889 | 0 | 0 | 0 |
| test | all | 0.178571 | 0.619048 | 0.625000 | 0.964286 | 0.964286 | 0.345238 | 0 | 0.035714 | 1 |
| test | coolant | 0.333333 | 0.916667 | 0.972222 | 1 | 1 | 0.083333 | 0 | 0 | 0 |
| test | hydraulics | 0.166667 | 0.833333 | 0.750000 | 0.833333 | 0.833333 | 0 | 0 | 0.166667 | 1 |
| test | probe | 0 | 0.133333 | 0.133333 | 1 | 1 | 0.866667 | 0 | 0 | 0 |

For G the test shortfall is 32/84. Of this, **29/84** separates promoting
all candidates from the best permitted subset. Probe accounts for 26/84
and coolant for 3/84. Thus probe alone accounts for 13/16 of the total
shortfall and the subset contrast for 29/32. A further **3/84** is
unreachable with the initial support in hydraulics. V − U is zero on both splits. On these records,
expanding the class of reorderings alone cannot improve the perfect
subset witness. The same support need not suffice on other faults.
P can follow a different ranking procedure and is outside this bound.

A true parent moved earlier can pass only misses or exchange places with
another hit in the binary relevance sequence. Removing a promoted miss
also cannot worsen any hit position in that sequence. Thus U is optimal,
possibly non-uniquely. Checking every subset of at most three present
parents suffices, since the first three promoted entries determine AP@3
for larger subsets. V attains the number of present hits capped at three
divided by the number of manipulated channels capped at three. The private
grader verifies these bounds and reproduces G before accepting each case.

### What changes in the first three positions?

Each entry counts **correct first leads / complete sets in three /
first-lead corrections / first-lead regressions / withdrawals**. Changes
are relative to A with two named leads. U and V describe particular
witnesses for AP, without separately optimizing these counts.

| Split | System | n | A | G | P | U | V |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| validation | all | 14 | 8 / 0 / 0 / 0 / 0 | 11 / 11 / 3 / 0 / 0 | 11 / 11 / 3 / 0 / 0 | 14 / 14 / 6 / 0 / 0 | 14 / 14 / 6 / 0 / 0 |
| validation | coolant | 6 | 3 / 0 / 0 / 0 / 0 | 6 / 6 / 3 / 0 / 0 | 6 / 6 / 3 / 0 / 0 | 6 / 6 / 3 / 0 / 0 | 6 / 6 / 3 / 0 / 0 |
| validation | hydraulics | 5 | 5 / 0 / 0 / 0 / 0 | 5 / 5 / 0 / 0 / 0 | 5 / 5 / 0 / 0 / 0 | 5 / 5 / 0 / 0 / 0 | 5 / 5 / 0 / 0 / 0 |
| validation | probe | 3 | 0 / 0 / 0 / 0 / 0 | 0 / 0 / 0 / 0 / 0 | 0 / 0 / 0 / 0 / 0 | 3 / 3 / 3 / 0 / 0 | 3 / 3 / 3 / 0 / 0 |
| test | all | 14 | 3 / 1 / 0 / 0 / 0 | 9 / 7 / 6 / 0 / 0 | 8 / 8 / 5 / 0 / 0 | 14 / 13 / 11 / 0 / 0 | 14 / 13 / 11 / 0 / 0 |
| test | coolant | 6 | 3 / 1 / 0 / 0 / 0 | 6 / 5 / 3 / 0 / 0 | 6 / 6 / 3 / 0 / 0 | 6 / 6 / 3 / 0 / 0 | 6 / 6 / 3 / 0 / 0 |
| test | hydraulics | 3 | 0 / 0 / 0 / 0 / 0 | 3 / 2 / 3 / 0 / 0 | 2 / 2 / 2 / 0 / 0 | 3 / 2 / 3 / 0 / 0 | 3 / 2 / 3 / 0 / 0 |
| test | probe | 5 | 0 / 0 / 0 / 0 / 0 | 0 / 0 / 0 / 0 / 0 | 0 / 0 / 0 / 0 / 0 | 5 / 5 / 5 / 0 / 0 | 5 / 5 / 5 / 0 / 0 |

At full test coverage G recovers more first leads than P (9 vs 8), but
fewer complete sets (7 vs 8). The five probe misses account for every
additional first lead in U versus G. The six additional complete sets
come from probe and coolant. Improving one criterion need not improve
the other. On test, the earlier Brier loss for improvement among
selected cases rose from 0.157683 to 0.164952 relative to uniform review.
This changes the population scored. It does not by itself diagnose a
calibration error. All four skipped single-alarm cases would have improved.

## Decision and reproduction

Keep the allocator experimental. Before ranking all parents above their
rivals, a useful independent measurement would have to distinguish
which candidates actually contributed, including joint faults. Missing
channels require widening the ranking's support. Check candidate exclusion
on the existing prefix before seeking additional authorized observations.
This audit establishes no measurement model, price, ability to predict
heterogeneous gains or transferable calibration. One scenario per
system per split precludes generalization to new systems. The Rust ESKG
and flat deliveries agree. This checks transport fidelity only. No causal
identification, new evidence source, identity update, production route
or independent corroboration follows.

The [protocol](https://github.com/Aeluin-Technologies/Galadril/blob/ab01d6bb2fbeac51a3d03014204888b4b0a6f40b/benchmarks/science/causrca_eval/OPPORTUNITY.md)
precedes the [remote audit](https://app.buildbuddy.io/invocation/f67645e0-56ff-4928-95cb-5202ca3a66e6)
at `705fe4e0479228edc284ff74cbf7026c27e30aca`, tree
`dc5ae6229bb4377bf81ba91023845fed778b5622`.
Use the same [locked archive](../causrca/lock.json), [roles and runners](TRIAGE_RESULTS.md).
Run only on a private BuildBuddy remote runner. The final grading action
has no network, requests 6 GB and exports only aggregate JSON. There is
no seed, fitting change, or new sample. The earlier evaluation's plan
digest is checked before evaluation truth and its complete score digest
before release. The released `opportunity.json` SHA-256 is
`90af3d0a43c9a677dfb961b79f7e1c008986f59dabb1f32a5f1da2ea3017ed24`.

```sh
bazel test --config=ci --config=ci-test --lockfile_mode=error \
  --spawn_strategy=remote --strategy=Genrule=remote \
  --strategy=TestRunner=remote --noremote_local_fallback \
  --nocache_test_results --runs_per_test=1 --flaky_test_attempts=1 \
  //benchmarks/science/causrca_eval:triage_opportunity
```
