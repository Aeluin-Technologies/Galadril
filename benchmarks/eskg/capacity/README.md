# Private capacity and query controls

This test exercises an **experimental PostgreSQL projection** on the
[shared disposable storage fixture](../storage/README.md). It creates
benchmark tables only inside that database. Neither the existing Vision
table layout nor a future complete ESKG engine can inherit these numbers.
There is no production migration, graph service, GOL runtime, distributed
publication fence, end-user policy evaluation or replicated delivery in
this control.

## Remote procedure

Use the authorized private BuildBuddy workflow. Retain the clean revision,
locked dependencies, action identity, worker class and image, raw results
and all failures. Confirm actual remote execution and no test-result reuse.

```sh
bazel test --config=ci --config=release --config=ci-benchmark \
  --nocache_test_results --spawn_strategy=remote --strategy=TestRunner=remote \
  --noremote_local_fallback //benchmarks/eskg/capacity:{controls_test,smoke_test}
bazel test --config=ci --config=release --config=ci-benchmark \
  --nocache_test_results --spawn_strategy=remote --strategy=TestRunner=remote \
  --noremote_local_fallback //benchmarks/eskg/capacity:github_test
```

The smoke population contains 10,000 synthetic occurrences, 1,000 entities,
100 batch corrections and eight requests per operation and pass. It runs
the same storage and measurement code. It establishes no scale result.

## Population and timing

Use the [TGB 2.0 authors' GitHub dataset](https://tgb.complexdatalab.com/docs/thg/),
derived from GH Archive and distributed under
[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). The
[upstream registry and capture](../tgb/README.md) identify the release.
[The client](corpus.py) checks the 589,665,629-byte SHA-256-pinned ZIP before
processing any members and verifies member sizes, CRCs, layout and headers.
The ZIP remains in isolated scratch space and is removed after parsing.
No data or endpoint keys belong in the test artifacts.

Take the first 10,000,000 original interactions in nondecreasing source time
and break ties by the one-based input ordinal. Keep every occurrence, even
for repeated endpoint, relation and time tuples. Exclude inverses and sampled
negatives. Require the exact 3,690,620 distinct endpoints from the
[prior independent replay](../results/1caa47625/tgb.json). Select their node
types from the complete 5,856,765-node catalogue. This chronological sample
overrepresents earlier activity. It cannot characterize the unseen tail.
The 100-million-fact extension remains unmeasured.

[The projection](projection.py) loads private temporary staging tables by
COPY in a transaction. It inserts the typed endpoint and occurrence tables
under forced RLS using a non-superuser application role with no bypass.
The committed tables and their tenant-leading primary and directional indexes
are logged. Staging tables disappear at commit. A dedicated client session
binds one fixture tenant. All sessions close at the end of their workload.
This test cannot validate cross-tenant security or revocation.

* Initial time excludes database bootstrap and pinned network acquisition.
  It includes archive verification, parsing, type coverage, staging,
  projection, index maintenance, statistics, commit and a full verified
  export. Compare this conservative total with 1,800 seconds.
* Correct the fixture annotation of every hundredth occurrence in one logged
  transaction. Exactly 100,000 distinct source facts receive an append-only
  version 2 with a correction flag. Time selection, inserts, foreign keys,
  commit and a read-back count against 180 seconds. Separately export and
  compare the entire domain at that cut. Report both timings. No claim
  follows for implicit change detection or general derivation maintenance.
* Each export compares every typed endpoint and every ordered fact field,
  version and annotation against source arrays. A count, ordering or value
  mismatch fails the run. The two exports cover simulated knowledge cuts
  one and two at the population's latest valid time.

## Query workload

[Requests](queries.py) use occurrence-level results. Return all rows,
including duplicate paths. Check every row against the in-memory source
index or controlled overlay. Timings include client round trip, result
decoding, independent validation and cardinality collection. The database
uses an indexed adjacency list. The client maintains arrays and sorted
endpoint indices linear in the population. No dense adjacency is built.

Freeze 1,000 requests per operation. For entity-keyed probes order nodes by
descending total incidence, then ID. Select 100 deliberately missing keys,
the first 100 hub ranks, 300 ranks by stride 7,919 modulo the top decile and
500 ranks by the same stride in the remaining population. Reuse exactly
these requests across passes. The top-decile rule can also sample a hub.
Each valid cut uses one of the source time quantiles at one third, two
thirds and the end, inclusively. Knowledge cuts alternate between the two
committed batches every three requests. These clocks are **simulated**.
They cannot establish when upstream observations became available.

| Operation | Measured response | p95 ceiling |
| --- | --- | ---: |
| Entity | Exact endpoint key and immutable type, or a miss | 100 ms |
| One hop | Ordered union of incoming and outgoing occurrences with relation, timestamp and endpoints. Count self-incidences once in output | 150 ms |
| Two hops | All outgoing occurrence pairs, including returns to the source, with final destinations, path count and distinct destinations | 500 ms |
| Snapshot | Incident facts up to the valid cut with their latest annotation version at the knowledge cut | 250 ms |
| Depth 20 | Synthetic dependency edges over real occurrence keys, alternating one chain and two paths sharing their final ancestor. Preserve both proofs | 1,000 ms |
| Revision | One new correction on a previously unchanged occurrence. Include commit and a separate read-back. The annotation has no derived consumers | 500 ms |

The one- and two-hop queries read the immutable observations. The ancestry
overlay is explicitly independent of corrections. Each write pass uses a
new set of occurrence ordinals, selecting consecutive keys while skipping
multiples of 100. Require exactly 6,000 separately committed version-3
annotations after all passes. No performance inference for high fan-out
revision propagation is supported.

For each operation use one client and then eight synchronous client threads
with fixed round-robin request assignments. Measure a new connection per
request including setup and close. Then perform one complete warmup, discard
its timings and measure one warm pass with one connection per thread. The
warm pass reuses populated database and OS caches but opens its own sessions.
The fresh-client condition also has unknown server and backing cache state.
**Cold database and backing-store latency are unavailable.** No cache flush
or privileged host operation is attempted.

## Limits and evidence

[BuildBuddy allocation properties](https://www.buildbuddy.io/docs/rbe-platforms/)
request eight CPUs and 34,359,738,368 bytes of RAM, with the shared Docker
scratch estimate. These are scheduling hints. `envelope_confirmed` remains
false because the client cannot authenticate the joint test, database and
service limits. Report the visible affinity, VM memory and swap, kernel,
client CPU, high-water RSS, client I/O and cgroup-v2 root counters at the
recorded checkpoints. Missing counters remain unknown. VM-wide or cgroup
values may include unrelated activity. They do not prove device writes,
peak service RSS, allocator activity or exclusive access to eight vCPUs and
32 GiB. Never sum WAL growth and device writes.

Bound query concurrency to eight, per-operation PostgreSQL work memory to
32 MiB, parallel workers per gather to zero, lock waits to ten seconds and
query statements to 30 seconds. Load and full verification statements
have a 30-minute cap. The driver caps the client at 90 minutes. A timeout,
interruption or correctness error invalidates the run. Preserve earlier
outputs as partial evidence. A failed or censored run has no qualifying
percentile.

Private undeclared artifacts include the following files.

* `storage.json` contains fixture image, versions, database size and WAL
  positions before and after the control.
* `ingestion.json` records load, update, both exports and resource snapshots.
* `plans.json` records representative analyzed plans by input stratum. Only
  whitelisted statistics, relation and index names survive. Multiply actual
  rows and filtered rows by loop counts when inspecting scans. Revision
  plans use rolled-back writes. Check for whole-table scans before interpreting
  any local measurement. A systematic full scan disqualifies a local query.
* Per-operation files carry raw anonymous request counts and latencies,
  nearest-rank p50, p95 and p99 by stratum and together, observed excess over
  the target and wall throughput. `capacity.json` summarizes the run.
  `failure.json` records a bounded error class and source locations if the
  client can report them. A worker kill can prevent final output.

These are single-run diagnostics. They do not satisfy the paired comparison,
cold-cache, hardware verification, authorization or engine qualification
requirements in the [benchmark plan](../../../docs/src/architecture/eskg-research/benchmarks.md).

## Two-hop timeout and follow-up protocol

The [initial full invocation](https://app.buildbuddy.io/invocation/a55263bc-4f5e-431a-b369-e7a6dee9ef42)
failed during the eight-client fresh-connection two-hop pass. PostgreSQL
cancelled a statement while the Python client consumed its result. The
worker remained alive. The initial diagnostics did not record the exact
failed request. No complete latency qualification follows from this run.

The retained client samples show a large skew. One-client request 21
expanded 234,137 first occurrences into 46,592,694 paths but only 18,381
distinct final destinations. Complete output and oracle comparison took
23.196 s with a fresh connection and 24.178 s warm. The next slowest warm
request took 2.141 s. The representative hub plan (request 1, a different
hub) used two `cap_out` index scans, a nested loop, memoization and
incremental sort. This supports fan-out and client backpressure as a
hypothesis. It cannot identify the cancelled plan. The initial Linux
6.18.57 worker reported AMD EPYC, CPU affinity 0–10, 34,439,240 KiB VM
memory, no swap and a 1,055,584 KiB client high-water RSS at failure.
Root CPU and memory quota files were unavailable. This worker does not
establish the requested eight-vCPU and 32-GiB limit.

The follow-up keeps the same ordered SQL, full response, per-statement
30-second limit and request schedule. It requests binary integer results
for two-hop paths. The oracle computes one interval per first occurrence
from the source index and uses cumulative ends to map each output position
back to its contributing pair. Compare at most 8,192 rows per block and
require exact end-of-stream. Retain all repetitions, validate targets and
calculate distinct destinations across the entire stream. The control test
compares this traversal with a separate nested-loop source replay across
empty, repeated and truncated intervals. Each phase reports its largest
response and slowest sample. A failing query logs its anonymous position,
pass, stratum, elapsed time and error class before failing the test.

## Supplemental PostgreSQL buffer experiments

Run the additional targets independently of the original connection and
throughput controls. Each test starts a new Firecracker action, disposable
database and private projection. The GitHub population, loading procedure,
two full exports, oracle, hard limits, request sequence and ceilings above
are unchanged.

```sh
bazel test --config=ci --config=release --config=ci-benchmark \
  --nocache_test_results --spawn_strategy=remote --strategy=TestRunner=remote \
  --noremote_local_fallback //benchmarks/eskg/capacity:{controls_test,smoke_cache_test,github_cache_test}
```

A separate operator connection to the disposable loopback fixture installs
[PostgreSQL 18 pg_buffercache](https://www.postgresql.org/docs/18/pgbuffercache.html)
and checkpoints the instance. It enumerates the four application-owned
projection tables and six indexes. Before a cold measurement it calls
`pg_buffercache_evict_relation` for each one. An independent scan of
`pg_buffercache` for the database and these files must find zero buffers.
A warm measurement requires positive residency after the preceding query
or batch. Any missing relation, unknown state or incomplete eviction fails
the run. Only restricted application sessions execute measured operations.

* For one client, reset before **each request**. Measure the cold request,
  check residency and immediately repeat it warm. Reuse the connection.
  Time only the complete operation and oracle. The private file includes
  all warm start page counts. There are 1,000 pairs per operation at scale.
* For eight clients, reset before **each operation's entire first pass**.
  Measure the same request schedule as a second pass without eviction.
  These are cold-start and warm throughput passes. A later request within
  the first pass may already benefit from cached pages.
* Use four disjoint sets of previously unchanged occurrences for corrections.
  Confirm the read-back and 4,000 new rows at scale. The warm correction
  has a different key. Positive residency does not imply a hit on every
  requested page. Queries exceeding buffer capacity may reread pages.

Each private report contains anonymous counts, latencies, observed residency
and resource snapshots. Single-client snapshots bracket all pairs including
eviction and checking. Eight-client snapshots bracket each pass. The first
CPU line of Linux `/proc/stat` records aggregate guest ticks at
`ticks_per_second`. Report deltas for user, nice, system, idle, I/O wait,
IRQ, soft IRQ and steal. Guest columns overlap user time. VM memory and
available memory are snapshots. Client high-water RSS is process-wide.
Cgroup v1 and v2 root limits, peaks and CPU counters remain unknown where
unavailable. The observed VM includes database work and executor overhead.
Scheduling hints do not enforce a joint 8-vCPU, 32-GiB limit.

The cold state pertains only to PostgreSQL shared buffers. Kernel, device
and hypervisor caches are uncontrolled. The fixed cold-then-warm order is
a storage diagnostic and supplies no randomized comparative estimate.

## Full-path transport follow-up

The [frozen row-stream run](https://app.buildbuddy.io/invocation/16dff1f8-81de-479b-99f3-fb30d2b3c2f6)
at `0551481cc` also failed. Request 21 completed in 16.072 seconds on
the fresh-client pass with all 46,592,694 paths. The same request during
the single-client warm-up failed after 30.285 seconds with QueryCanceled.
The original incomplete run and this subsequent failure remain adverse
evidence. Neither establishes passing complete-workload latency.

The next revision changes the two-hop wire format in **both** suites.
Transmit each nonempty first ordinal followed by the ordered concatenation
of second ordinals and final destinations. Each pair is two big-endian
signed 64-bit integers. Every logical occurrence still occupies its own
16 bytes, even on a revisit. The first ordinal repeats implicitly within
its group. The query keeps both indexed joins and returns every group in
first-ordinal order. It never uses DISTINCT, a limit or sampling.

The worker constructs an additional 160,000,000-byte source-side pair array
before measuring requests. It derives group boundaries independently by
searching sorted source postings. It compares every first ordinal and every
byte of the associated sequence, checks end-of-stream and accounts for
all rows. Only the distinct-destination counter can reuse a previously
examined destination interval. The control test cross-checks this encoding
against the original row stream and nested-loop oracle, including truncation,
reordering, extra rows and malformed payloads. Query timers still include
all result transfer, validation and cardinality collection. Retain the same
30-second statement timeout. Compare aggregate path and destination counts
across versions before interpreting timing. Physical network bytes, client
memory and SQL plans differ. The fresh-client, warm pooled and controlled
eviction conditions remain separate.

The [first grouped run](https://app.buildbuddy.io/invocation/35f2a7e9-9b79-4cbf-a1fd-05cfbec27b2f)
at `0ed493260` timed out at 30.170 seconds on request 21 during the fresh
single-client pass. The representative hub plan showed 406,107 inner
aggregate executions for 406,107 first hops. This plan establishes repeated
execution for the measured hub only. It cannot establish the exact cancelled
plan or a general benefit from grouped encoding.

Starting at `f4c1945ad`, each request computes the earliest outgoing ordinal
per intermediate destination. It returns a first ordinal and a reference
to that exemplar for every first hop. Only the exemplar carries the full
ordered pair list. An empty list has no payload. The client rejects
non-monotone first ordinals and unresolved backward references, expands
the references in first-hop order and applies the same byte-for-byte oracle
to every resulting group. The payload budget is 160,000,000 bytes per
request before expansion because each of at most ten million second edges
can occur under only one distinct intermediate source. The reference map
and first-hop arrays require additional memory. This physical encoding
changes neither the occurrence-level answer nor the independent 30-second
statement cap. Do not equate server rows or encoded bytes with logical
second-hop paths. Comparisons across encodings and worker allocations are
descriptive only.

The [initial reference-encoded cache run](https://app.buildbuddy.io/invocation/46d93a32-d7d9-4c9d-bd2a-8cdf058dfc5a)
failed its residency invariant before completing the first 1,000 entity
pairs. The initial failure report did not distinguish nonzero cold pages,
zero warm pages or a relation count mismatch. Its values cannot qualify
the cache experiment. A follow-up isolates the test tables from concurrent
maintenance with a SHARE UPDATE EXCLUSIVE lock. This permits ordinary
queries and inserts on the disposable projection. The operator snapshots
file identities and evicts only fixture relations with resident buffers.
An independent rescan still requires zero cold pages and positive warm
residency. A violation reports the state, relation count and page count.
This intervention controls a possible confounder without establishing the
cause of the earlier failure.
