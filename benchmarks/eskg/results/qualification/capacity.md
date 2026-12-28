# GitHub storage capacity measurements

Three full targets completed all 24 latency cells each. Each observed p95
below the specified ceilings. They used **different query encodings and
different cache protocols**. These measurements cover a private projection.
The [bounded results](capacity.json) retain exact revisions, invocation
IDs, per-target Bazel status and duration, source counts, available
resource observations, p50, p95, p99, maxima and two-hop diagnostics.

## Scope and evidence

Follow the [capacity protocol](../../capacity/README.md) at the recorded
revision using the [remote procedure](README.md). Each full run used the
same first 10,000,000 original interactions from the pinned TGB 2.0
[thgl-github](https://tgb.complexdatalab.com/docs/thg/) release, derived
from GH Archive under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
The chronological prefix contains 3,690,620 typed endpoints. The experimental
PostgreSQL projection preserves every original occurrence. Corrections
are controlled append-only annotations. This is separate from the OC
workload, journal replay, production authorization and solver maintenance.

| Run | Source revision | Full targets at capture |
| --- | --- | --- |
| [partition](https://app.buildbuddy.io/invocation/a952e25d-8216-4fd8-b312-5cb120a13600) | `c2cf5d73144d34a61d0890baa36c47d4cd28c8ed` | Row-stream cache passed in 2,677.383 s |
| [grouped](https://app.buildbuddy.io/invocation/35f2a7e9-9b79-4cbf-a1fd-05cfbec27b2f) | `0ed49326058cb17ec3ee6345d2fbc9e1d1525e8d` | Grouped stream failed, cache passed in 2,757.067 s |
| [frontier](https://app.buildbuddy.io/invocation/46d93a32-d7d9-4c9d-bd2a-8cdf058dfc5a) | `f4c1945adf9252af5e516fd822ebcb8e468d2914` | Reference-encoded stream passed in 968.413 s, cache failed |
| [residency](https://app.buildbuddy.io/invocation/a4cc3358-f6fe-46c6-aa5b-3b7ccf769d65) | `b310247b9bbad758f360e511a75422df980b753c` | Revised cache failed in 5,748.240 s, client deadline |

These statuses apply to the individual capacity targets. The partition
invocation also contained failures outside this package. A passing smoke
target or partial measurement cannot establish a full result.

The completed full-scale attempts reported Linux 6.18.57, AMD EPYC,
11 CPUs in the affinity mask, 34,439,240 KiB total guest memory and no
swap. Actions used the Docker-enabled Firecracker worker. The requested
8-vCPU, 32-GiB limit was **not verified**. Visible memory is a guest total,
not process RSS. The bounded logs do not establish device I/O, joint
CPU time, allocation peaks or service-exclusive resource usage.

## Durable projection writes

Seconds from the client measurements. Initial timing excludes download
and database startup, includes the first complete source comparison and
has a 1,800 s ceiling. The correction timer includes the committed count
check for 100,000 distinct records and has a 180 s ceiling. The final
column reports the separate second full export and comparison. Write
measurements from later failed targets remain partial evidence.

| Attempt | Initial | Corrections | Second export |
| --- | ---: | ---: | ---: |
| partition cache | 214.738 | 2.539 | 11.194 |
| grouped stream, partial | 254.755 | 3.446 | 9.428 |
| grouped cache | 241.235 | 3.299 | 25.353 |
| frontier cache, partial | 213.541 | 3.265 | 7.945 |
| frontier stream | 321.070 | 4.402 | 15.723 |
| residency cache, partial | 343.305 | 5.894 | 16.426 |

## Query latency

Each cell gives nearest-rank p95 in milliseconds over 1,000 requests.
The timer covers the full response and validation. Every read uses the
same frozen keys and logical cuts. Writes use disjoint correction slots.
Results reflect single executions. The order and encodings preclude
a randomized paired comparison.

### Partition, PostgreSQL shared buffers

Single-client cold starts required zero resident projection buffers before
**each request**. Each warm repeat required positive residency. The
eight-client cold-start pass required zero only before the entire pass.
The warm pass followed immediately. Kernel and backing caches were
uncontrolled. Warm corrections address distinct keys.

| Operation | Ceiling | 1 cold | 1 warm | 8 cold start | 8 warm |
| --- | ---: | ---: | ---: | ---: | ---: |
| Entity | 100 | 1.842 | 1.667 | 11.547 | 9.616 |
| One hop | 150 | 23.083 | 8.696 | 39.682 | 19.773 |
| Two hops | 500 | 50.992 | 11.932 | 21.042 | 21.463 |
| Snapshot | 250 | 61.894 | 12.545 | 18.842 | 16.453 |
| Depth 20 | 1,000 | 2.105 | 1.946 | 12.271 | 10.870 |
| Revision | 500 | 5.489 | 5.783 | 21.295 | 18.110 |

### Grouped, PostgreSQL shared buffers

The [attempts](grouped.jsonl) distinguish the failed fresh connection
trial from this completed buffer trial. The latter used the same residency
protocol as the partition trial. Its slowest cold two-hop operation with
one client took 26.183 s.

| Operation | Ceiling | 1 cold | 1 warm | 8 cold start | 8 warm |
| --- | ---: | ---: | ---: | ---: | ---: |
| Entity | 100 | 2.100 | 2.090 | 11.417 | 9.983 |
| One hop | 150 | 21.546 | 9.556 | 38.610 | 19.806 |
| Two hops | 500 | 49.422 | 13.262 | 30.456 | 20.666 |
| Snapshot | 250 | 85.528 | 11.978 | 18.004 | 17.073 |
| Depth 20 | 1,000 | 2.060 | 2.009 | 11.442 | 9.228 |
| Revision | 500 | 3.611 | 3.401 | 22.176 | 20.836 |

### Frontier, connection reuse

Fresh connections include setup and close. Warm pooled sessions follow
a complete warm-up pass. Neither condition enforces cold storage.

| Operation | Ceiling | 1 fresh | 1 warm | 8 fresh | 8 warm |
| --- | ---: | ---: | ---: | ---: | ---: |
| Entity | 100 | 16.315 | 0.455 | 33.373 | 5.296 |
| One hop | 150 | 32.815 | 9.530 | 88.389 | 19.468 |
| Two hops | 500 | 50.664 | 14.591 | 217.479 | 22.145 |
| Snapshot | 250 | 38.952 | 13.666 | 77.356 | 17.060 |
| Depth 20 | 1,000 | 21.956 | 1.119 | 40.249 | 5.730 |
| Revision | 500 | 30.338 | 1.472 | 43.184 | 12.099 |

## Tail behavior and failures

Request 21 yielded 234,137 first occurrences, 46,592,694 paths and
18,381 distinct final destinations. The partition one-client cold and
warm times were 16.864 s and 15.887 s. Frontier transmitted repeated
second-hop lists through backward references, expanded every occurrence
and verified the complete ordered sequence. Its one-client fresh and
warm times were 2.085 s and 1.687 s. The eight-client fresh observation
still took 14.695 s. Aggregate p95 obscures this cost. The numbers do
not isolate the causal effect of encoding.

The grouped fresh single-client query for request 21 was cancelled at
30.170 s under a 30 s statement limit. Its preceding 20 cells are retained
in JSON as partial results. The frontier cache target failed its residency
check during the first entity batch, before a full latency cell completed.
That diagnostic did not distinguish nonzero cold pages, zero warm pages
or an unexpected relation count.

The optimized [residency variant](residency.jsonl) excluded concurrent
table maintenance and distinguished those conditions. The controls and
small cache fixture passed. The full run exceeded the driver's 5,400 s
client deadline after reporting 20 cells of 1,000 requests. Their p95
values stayed below the ceilings. None of the four two-hop cells produced
a result. The target failed. The evidence cannot identify the statement
or time spent on cache preparation at expiry. Before revisiting this
workload, record separate eviction, validation and query elapsed times
per batch while retaining the current limits.
