# Graphalytics private controls

Use the [publisher's corrected EVLP archives](https://ldbcouncil.org/benchmarks/graphalytics/datasets/)
and [Graphalytics v1.0.5](https://arxiv.org/pdf/2011.15028v6), sections 2.2–2.5.
Keep archives and outputs private. The specification's licence does not
establish redistribution rights for each input graph. No platform score,
performance qualification, temporal fidelity or ESKG integration follows.

## Reproduction on authorized workers

The inventory targets fetch public data only. They stream Zstandard through the
locked PyArrow wheel, accept bounded plain tar members by unique basename and
report the archive and member SHA-256 values plus public graph descriptors.
Review these identities independently before updating pinned inputs. A changed
archive must stop a pinned run. Keep inventory and validation results separate.

```sh
bazel test --config=ci --nocache_test_results \
  //benchmarks/eskg/graphalytics:{inventory,validation,controls,worker}_test
bazel test --config=ci --nocache_test_results --test_output=all \
  //benchmarks/eskg/graphalytics:{patents,weights,graph500}_inventory
```

Record the source revision, invocation, worker size and raw output alongside
each run. Timings are nanoseconds. Shared load covers EVLP validation and sparse
matrix construction. The worker records reference read, algorithm call,
candidate output, comparison and wall time separately. Wall time excludes
acquisition and decompression. Per-pair load plus computation and output reuses
a shared load measurement. Timing is diagnostic only.

## Reading the evidence

Each applicable reference must contain exactly one value for every input
vertex. Sparse identifiers remain unsigned 64-bit integers. Edges must be
sorted, unique, loop-free, and use existing endpoints. Undirected rows normally
list the smaller endpoint first. Weighted graphs require one finite nonnegative double
per edge, including explicit zero. Never synthesize SSSP weights.

**Reference domain and coverage** checks the published result shape, IDs and
numeric domains. **Supplemental SciPy** additionally uses sparse Dijkstra for
source distances (unweighted for BFS) and weak connected components for WCC,
writes a full result file, reads it back and compares every vertex. BFS encodes
unreachable vertices as 9223372036854775807 and SSSP uses positive infinity.
The bounded worker profile covers at most 10 million vertices and 150 million
edges. These checks do not qualify a GraphBLAS or ESKG implementation.

The additional sparse PageRank, local clustering and label propagation
controls are bounded to four million vertices and 35 million input edges,
with one additional profile for the exact pinned undirected graph500-23 shape.
They use the unweighted topology, including explicit zero-weight edges.
The [first graph500 replay](https://app.buildbuddy.io/invocation/4fe94e11-eb81-4449-af78-a9f6bd2d49d7)
checked only reference shape and coverage for these three algorithms.
Verify the per-algorithm evidence field before counting a match.

To validate independent output, invoke the private `:compare` executable on a
worker with the algorithm name, approved vertex file, matching official
reference file and a single candidate file. Use space-delimited ASCII records
with no header. Preserve decimal integer identifiers, duplicate rows and the
original output precision when collecting shards. The comparison rejects
missing, duplicate or foreign IDs and permits arbitrary output row order.

| Algorithm | Whole-file criterion |
| --- | --- |
| bfs, cdlp | Exact depth or community label per vertex |
| wcc | A bijection between component labels, permitting renaming |
| pr, lcc, sssp | Absolute error at most 0.0001 times the absolute reference. Exact zero and identical unreachable sets required. |

The [official driver](https://github.com/ldbc/ldbc_graphalytics) and
[SuiteSparse platform](https://github.com/ldbc/ldbc_graphalytics_platforms_graphblas)
require a separately pinned Maven, CMake, SuiteSparse and LAGraph deployment.
Bring its recorded algorithm parameters, source artifacts, driver logs and
candidate files into an independent run. Do not treat validation of reference
files alone as an executed algorithm.

## Frozen releases and controls

The [initial inventory](https://app.buildbuddy.io/invocation/7c26c572-1942-4d24-adf0-6d17b74e1dcb)
identified six complete archives. [Archive pins](release.py) bind the graph,
descriptor and all applicable references together. These are first-capture
digests, without an independent publisher signature.

| Graph | Vertices | Edges | Direction | BFS / SSSP source | Published algorithms |
| --- | ---: | ---: | --- | --- | --- |
| cit-Patents | 3,774,768 | 16,518,948 | directed | 6009541 / absent | BFS, CDLP, LCC, PR, WCC |
| test-sssp-directed | 10 | 13 | directed | absent / 1 | SSSP |
| test-sssp-undirected | 12 | 14 | undirected | absent / 1 | SSSP |
| kgs | 832,247 | 17,891,698 | undirected | 239044 / 239044 | All six |
| datagen-7_5-fb | 633,432 | 34,185,747 | undirected | 6 / 6 | All six |
| graph500-23 | 4,610,222 | 129,333,677 | undirected | 7348998 / absent | BFS, CDLP, LCC, PR, WCC |

Where applicable the descriptors set CDLP to ten iterations maximum and
PageRank to ten iterations with damping 0.85. For CDLP use synchronous
updates, count both incident directions and break ties by smallest label.
The test-sssp-undirected descriptor names the vertex file for both inputs.
The pinned worker flags this discrepancy and uses the accompanying three-column
`test-sssp-undirected.e` as the edge file in this one case. Keep the original
descriptor unchanged and report this control separately.

The [first validation](https://app.buildbuddy.io/invocation/085287ef-2667-4c38-b98a-776878cd68a4)
rejected two inputs. The [row inventory](https://app.buildbuddy.io/invocation/17ee9c10-867a-4116-b331-eac7b858f942)
found 16,518,947 strictly ordered loop-free edges for cit-Patents, one
fewer than declared. Of these, 16,518,209 have descending endpoints.
Use exactly those rows and report both counts. The graph500-23 file
contains 63,951,071 descending pairs among 129,333,677 rows. Require no
overlap with the sparse transpose before treating the file as undirected.
Both exceptions require the pinned archive and these exact counts.
Missing or unexpected output rows always fail validation.

```sh
bazel test --config=ci --nocache_test_results --test_output=all \
  //benchmarks/eskg/graphalytics:{patents,fixtures,kgs,datagen,graph500}_control
```
