# Qualification ledger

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
