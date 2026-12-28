# Qualification ledger

See the [review follow-up](review.md) for the corrected measurement
boundaries, [capacity report](capacity.md) for the ten-million-fact
projection and [reception record](reception.md) for the status of each
acceptance gate. Earlier negative results are retained below.

The [initial measurements](../1caa47625/README.md) precede restoration of
the engine. The files here are later development experiments. Each JSONL
starts with the exact source SHA, BuildBuddy invocation, client exit status
and observed Bazel test attempts. Subsequent lines contain selected resource
counters, cardinalities or digests from the corresponding test outputs.
Keep failed invocations and passing individual targets separate. Missing
counters are unknown. No private inputs, raw host logs or API headers belong
in this directory.

## Reproduction and limits

Use the repository's Bazel 9.3.0 client with remote Linux workers, the
[image and worker properties](../../worker.bzl), the package BUILD files
at the recorded revision and the labels in the first JSON object. The
experiments below use fastbuild unless marked optimized.

```sh
bazel test --config=ci --nostamp --spawn_strategy=remote --strategy=TestRunner=remote \
  --noremote_local_fallback --nocache_test_results --keep_going --test_output=all \
  --remote_timeout=3600s --test_timeout=-1,-1,2400,14400 <labels>
```

For optimized runs add `--config=release --config=ci-benchmark --nostamp
--jobs=8 --remote_timeout=15000s` after the other flags. Provision credentials
separately. The records check the remote execution strategy and both cache
flags on individual test attempts. Builds can use remote action cache hits.
Worker resource requests do not certify hardware or effective cgroup limits.
Consult the package protocols for timing boundaries. Process CPU, elapsed
time, logical bytes, filesystem block counts and retained database size
measure different things. Do not compare isolated worker times as paired
samples. No result here authorizes production rollout.

## Component and storage checks

The [first replay](https://app.buildbuddy.io/invocation/aaaa62c4-86ad-46f7-aa42-29e7496ec8df)
and [post-review replay](https://app.buildbuddy.io/invocation/df2c9932-944e-4c74-87b5-4ad4006f7736)
each passed seven targets. See [attempts before](pr2-verified.jsonl) and
[after](pr2-final.jsonl). The second exercises archive replacement,
frontier column permissions and production after recording. It covers
10,000 independent in-memory histories, 100 simulated producer histories
and 100 PostgreSQL writer interruptions. None establishes database process
crash safety, independent custody or live distributed policy revocation.

The [optimized follow-up](https://app.buildbuddy.io/invocation/85bf4b53-a1d7-4478-bce2-ee0aa409a1fa)
passed nine targets including paired dispatch over 64 corrected populations.
[Worker measurements](proof-release.jsonl) cover the standalone solver
baseline. Calibration checks both branches against exact materializations
on the same inputs. Its in-sample decision counts do not estimate speedup
on previously unseen changes.

[Final component run](https://app.buildbuddy.io/invocation/bb0f9e1d-560b-4671-9efe-cb129a57f4b8)
on 684887131 passed [all nine optimized targets](proof-verified.jsonl).
The additions reject oversized calibration inputs before cloning, check
the host environment key and both control pins, bind explanations to the
requested commitment and preserve each base fact's issuer list. The
[engineering build](https://app.buildbuddy.io/invocation/3c99733a-95e3-4da9-9976-37a19f1ab9e0)
checked 13 Rust targets. These are scoped checks.

[Public controls](https://app.buildbuddy.io/invocation/4fe94e11-eb81-4449-af78-a9f6bd2d49d7)
passed 16 of 17 tests. See [observations](frozen-reference.jsonl).
PostgreSQL 18.7 and Soufflé 2.5 agreed with 80,000 signed closure frames.
Feldera matched 10,000 contexts at each of eight steps. Differential Dataflow
failed compilation with an incompatible transitive derive. The [comparison
protocol](../../comparison/README.md) records the dependency correction and
timing boundaries. No RDFox performance data is available. These finite
controls cover explicit refutation, not inference by absence.

Graphalytics compared all published vertex values for five algorithms on
cit-Patents and all six on kgs and datagen-7_5-fb, including weighted SSSP.
The [input audit](../../graphalytics/README.md) preserves the one-row
cit-Patents discrepancy. On graph500-23 this invocation recomputed BFS and
WCC. It checked the output domains only for the other three. These are
independent sparse controls. They do not measure certified GOL inference.

## TGB and the high-degree query

[Chronology and capacity](https://app.buildbuddy.io/invocation/16dff1f8-81de-479b-99f3-fb30d2b3c2f6)
passed five of six targets. The [projection results](frozen-capacity.jsonl)
cover all time-ordered occurrences and observed chronological splits in the
[TGB protocol](../../tgb/README.md). Insertions and retirements after the
real prefix are simulated.

| Dataset | Events | Relations | Queries checked | Wall s | CPU s | Max RSS KiB | Retained bytes |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| tkgl-polecat | 1,779,610 | 16 | 61,440 | 13.717 | 13.674 | 199,424 | 78,392,952 |
| thgl-github | 17,499,577 | 14 | 61,440 | 128.821 | 128.648 | 1,544,300 | 770,075,596 |

The projection excludes download and makes no link prediction. The
separate 10M-fact PostgreSQL trial timed out on two-hop warm-up at request
index 21 with one client. The high-degree case has 46,592,694 paths.
Keep the 30-second limit. Grouping by first ordinal can reduce transfer
overhead if the complete ordered second-hop sequence is still checked.
The failed run does not establish a p95, even for operations that completed.

The [optimized journal replay](https://app.buildbuddy.io/invocation/bdc2072d-11d9-4484-a04d-19141d5492aa)
passed [four targets](journal.jsonl). Each event entered the Rust ESKG
journal in independent 4,096-ordinal partitions. Five historical cuts for
1,024 selected keys per dataset matched the raw source oracle. The verifier
checked 267,788 visible POLECAT occurrences in total across these cuts
and 3,399,268 GitHub occurrences. The child process completed in 2.527
and 25.489 seconds respectively, including streaming and result transfer.
Its peak RSS includes the inherited process high-water mark. No global
cross-partition activation or simultaneous residency was measured.

## Madrid and IncRML

[Earlier Madrid replay](https://app.buildbuddy.io/invocation/3027bd8e-0dd5-4f86-8405-42b8ce1f493f)
passed 10 of 14 tests. [Results](frozen-madrid.jsonl) include successful
GTFS-10 disk and memory evaluations with identical digests over all 30
query bags. One run used 255.357 and 116.968 process CPU seconds respectively.
Preserve the native SQL decimal representation and the resulting differences
in three GTFS-1 query bags. See the [mapping protocol](../../gtfs/README.md).

[Paired experiment](https://app.buildbuddy.io/invocation/85226f2d-890d-44a2-b8f4-26efd688bdc5)
passed all six tests. The [raw pairs](paired.jsonl) include 28 Madrid
GTFS-1 segment comparisons. Each recomputed every affected rule file and
verified all retained and rewritten bytes against a fresh reconstruction.
The 1% cells and the 5% modification cell selected zero keys. They cannot
qualify nonempty updates. At 50% the full-to-incremental elapsed ratio was
1.02 for deletion and 154.53 for modification. The cases touch different
tables. Neither is a general crossover estimate. Query index maintenance,
source generation and durable publication are outside the paired timers.

| Natural series | Versions | Full updates s | Implicit updates s | Explicit updates incl. generation s | Full logical bytes | Delta logical bytes |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| BlueBike | 1,440 | 1.852 | 1.219 | 1.187 | 4,919,497 | 61,952 |
| NMBS | 7 | 0.518 | 0.543 | 0.459 | 30,079,810 | 34,825,626 |

Times exclude initialization and acquisition. Bytes include the initial
publication. With acquisition, verification and publication included, full
and implicit totals are 23.430 and 22.797 seconds on BlueBike, 114.253 and
114.246 seconds on NMBS. Source replay uses a derived edit stream. It does
not reproduce the authors' engine or certify RDF materialization.

Controlled implicit updates missed several targets. At 1% the elapsed
ratio across four edit types was 1.06–3.43 for BlueBike and 3.08–3.66 for
NMBS. At 5% the ranges were 1.23–1.98 and 2.71–3.89. At 25% the minima
were 0.81 and 1.36. At 50% both populations contain slower and faster
cases. At 100% NMBS deletion a fresh empty snapshot took 1.240 ms against
102.555 ms for the implicit journal. The 25% overhead cap fails. BlueBike
at 0% wrote fewer logical bytes but missed the fivefold CPU reduction.
NMBS retained more logical delta bytes than full images. Evaluate replacing
an expensive delta with a new checkpoint while retaining the entire prior
history. Single pairs cannot establish a stable speedup.

## Adaptive follow-up

[The optimized suite](https://app.buildbuddy.io/invocation/db51ff8f-224b-4c21-bca9-ddd991306d10)
passed [42 targets](matrix.jsonl) on ce8de597f. In this run the fourth
publication arm chose an image or edits from encoded sizes and retained
the original prefix. NMBS complete deletion took 0.703 ms adaptive,
0.780 ms full and 70.741 ms implicit. The adaptive path wrote 12 bytes.
On the natural NMBS updates the adaptive path took 683.548 ms against
435.215 ms full and 546.734 ms implicit. Both adaptive and full retained
30,079,810 logical bytes including the initial state. BlueBike natural
updates took 1,320.459 ms adaptive against 1,271.656 ms implicit. This
rule optimizes retained bytes. It does not consistently minimize latency.
Differential Dataflow also matched all 80,000 signed frames after pinning
the derive. Check its matched counts separately from the other engines.

The source timers in these early runs charged an extra reference encoding
and digest to full reconstruction. The treatment order was also fixed.
Keep the observations as development diagnostics only. Starting with
675fcf8d7, the reference digest is computed outside all publication timers.
Each repeated replay uses a different rotation of a seeded permutation per
release. Report incomplete sets of rotations explicitly.

The [balanced optimized runs](https://app.buildbuddy.io/invocation/37d335f7-8f32-4622-a773-f8e40d6d2158)
passed [12 targets](balanced.jsonl) including four rotations on each series.
The following medians cover natural updates after initialization. The last
column includes acquisition, verification and publication in each phase.

| Population | Full s | Implicit s | Explicit incl. generation s | Adaptive s | Inclusive full / implicit s |
| --- | ---: | ---: | ---: | ---: | ---: |
| BlueBike | 1.831 | 1.293 | 1.239 | 1.251 | 24.503 / 23.998 |
| NMBS | 0.505 | 0.721 | 0.604 | 0.833 | 171.136 / 171.385 |

For each controlled operation take the median of four paired candidate / full
cost ratios, then report the minimum and maximum across the four operations.
The 0% row measures CPU, the others measure elapsed time. Lower is better.
The explicit arm includes change generation. At 75% and 100% the cap is
1.25. An earlier table used the inverse ratio before aggregation. With four
samples this changes the median. For NMBS insertion at 100%, the corrected
implicit ratio is 0.749723. The four rotations remain exploratory. They
precede the independent readback of all three fixed-policy streams.

| Rate | BlueBike implicit | Adaptive | Explicit | NMBS implicit | Adaptive | Explicit |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 0% | 0.407–0.639 | 0.488–0.625 | 0.458–0.597 | 0.207–0.376 | 0.208–0.386 | 0.062–0.116 |
| 1% | 0.508–0.758 | 0.550–0.785 | 0.575–0.812 | 0.281–0.410 | 0.284–0.392 | 0.102–0.150 |
| 5% | 0.702–0.923 | 0.687–0.823 | 0.680–0.821 | 0.316–0.425 | 0.271–0.423 | 0.168–0.211 |
| 25% | 0.875–1.163 | 0.880–1.033 | 0.896–1.382 | 0.365–0.826 | 0.359–0.894 | 0.272–0.526 |
| 50% | 0.952–1.022 | 0.948–1.054 | 0.859–1.040 | 0.459–2.000 | 0.369–1.850 | 0.311–1.391 |
| 75% | 0.927–1.043 | 0.962–1.154 | 0.928–1.063 | 0.792–4.145 | 0.555–3.264 | 0.385–3.328 |
| 100% | 0.805–1.524 | 0.812–1.108 | 0.937–1.533 | 0.750–62.628 | 0.550–2.062 | 0.555–53.238 |

Neither series meets all thresholds. BlueBike's natural journal retained
61,952 logical bytes against 4,919,497 for images. NMBS used 34,825,626
implicit or 30,079,810 adaptive against 30,079,810 full. No twofold
retention gain there. A size-only rule misses the cost of discovering
changes. Evaluate an authenticated unchanged manifest before decoding and
calibrate on held-out change shapes including complete deletions. The
smallest cells and four repeats cannot establish deployment thresholds.

## Large input checks and Madrid variants

The [inventory run](https://app.buildbuddy.io/invocation/9dd178c4-dba2-433a-bee9-dbca50bc79f8)
established [the full archive pins](release-check.jsonl) for KMI and VVC.
Six MongoDB targets in that invocation failed before query evaluation.
The [subsequent Madrid run](https://app.buildbuddy.io/invocation/960864ff-315c-47f2-8c1e-817f35fe5042)
passed [23 targets](madrid-rows.jsonl), including MongoDB and five
heterogeneous rotations at scales 1 and 10. Each of the 28 changes at
scale 10 ran all 30 queries in addition to the base case. The scale 100
partitioned base returned 40,343,604 bindings, took 1,889.372 process CPU
seconds and reached 7,168,296 KiB peak RSS. The materialization occupied
7,228,928,338 logical bytes. This is a count over query bags with multiplicity.

Every scale 10 base distribution reported 4,032,273 bindings and identical
per-query counts. MongoDB, XML, JSON and rotations 0, 1 and 4 matched the
CSV digest. SQL and rotations 2 and 3 each produced a distinct digest.
At scale 1, rotation 3 had the SQL digest and the other four matched CSV.
Equal cardinalities do not establish equal RDF terms. Resolve the differences
at the native lexical and mapping boundaries before claiming interchangeability.

The [partitioned maintenance trial](https://app.buildbuddy.io/invocation/d2f12671-752e-43e1-953f-1a16f56348ca)
at scale 100 selected 25 keys for 5% modification. It rewrote 13 of 86
segments, 3,492,000 logical bytes, in 148.153 ms against 334.258 s for the
complete image. This [single pair](weather.jsonl) excludes source
reconciliation and index costs. The scale 1 cell selected no keys.
The same invocation rejected weather replay at the observation budget.
An independent [three-member diagnostic](https://app.buildbuddy.io/invocation/f263912a-b128-4836-bfbf-b68198d9a640)
found [zero adjacent file identifier overlap](kmi-keys.jsonl) despite
591,532 and 591,558 common station-time measurements. Keep FIDs as source
metadata and validate station-time uniqueness before replay.
The [traffic attempt](https://app.buildbuddy.io/invocation/a8446ff2-dfe4-4374-984b-3398ebbd1aee)
stopped at a [range request](traffic-verified.jsonl) with HTTP 500.
It provides no completed replay measurement.

## Social Network Benchmark

The [first paired-scale invocation](https://app.buildbuddy.io/invocation/975d2ee1-5186-42d6-aa4f-10fc1dc02c74)
passed [four of six targets](frozen-snb.jsonl). Interactive SF1 covered
all 29 operation types with 20,014 measured requests, 1,621 late starts
and 91.9% punctuality. The 95% timing gate failed. The SF10 validation
parameter generator exceeded 1,200 seconds. Its workload did not complete.
The BI SF1 power control completed. SF10 refused a nonfunctional Comment
projection. Retain the failed result separately from corrected runs. See
the [Interactive](../../snb/interactive/README.md) and
[BI](../../snb/bi/README.md) protocols for departures from audited runs.

## Gateway evidence

The [initial anchor checks](https://app.buildbuddy.io/invocation/6a6d0b46-89f5-4160-8f3e-99b5633a1580)
passed [two targets](evidence-anchor.jsonl) with `--test_arg=evidence`.
This covered 4 integration tests and 37 filtered tests. Review found
that a discarded row at a private batch boundary was subject to the same
content check as an authorized client continuation. Wide fallback identifiers
could exceed the envelope limit. These cases are outside this run.

[The corrected scan](https://app.buildbuddy.io/invocation/5112c6aa-1b8e-4f11-b810-50f027d1c221)
passed [both filtered targets](evidence-resume.jsonl) with 4 integration
tests and 38 matching Gateway tests. Only the authenticated continuation
can require a content match. The internal batch key cannot serialize.
At this revision the 256-row saturation guard still failed closed and
could affect availability. The subsequent two-phase read is documented
in the [review follow-up](review.md).
