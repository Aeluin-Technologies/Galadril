# Native associative benchmark protocol v1

This synthetic kernel comparison complements the [scientific benchmark](../../../../benchmarks/ESKG.md).
All profiles use a single tenant and one concurrent caller. No labels,
source annotations, relevant-document IDs or ground truth enter retrieval.
Seeds are specified directly. Expected values live in the test harness.
Each case has an isolated identity namespace. No mutable state passes
between studies. Preserve failed runs. No latency threshold or superiority claim applies.

## BuildBuddy replay

Run the following standalone on an authorized BuildBuddy worker, with
the repository's remote credentials configured outside the tree.

```sh
bazel test --config=ci --noannounce_rc --nostamp -c opt --nocache_test_results \
  --spawn_strategy=remote --strategy=TestRunner=remote --noremote_local_fallback \
  --test_arg=--nocapture --test_arg=--test-threads=1 --test_output=all \
  //platform/eskg/associative/benchmarks:walk_benchmark_test
```

Record the checkout revision, invocation ID, compiler, worker CPU and
memory class, concurrency and raw test log. Keep each repetition in order.
Elapsed nanoseconds come from a monotonic wall clock. Each native walk
starts from new seeds and rebuilds rows in process. Worker startup, cold
hardware caches and process isolation are outside the measurement.
Small samples support inspection of individual runs only.

## Extracted graph control

The [pinned extraction](../../../../third_party/hipporag/PROVENANCE.json)
at HippoRAG `d5c8329422e0a0b834a15874545cb6a74b4f9b26` produced the
24 frozen scores in `benchmark.rs`. Replay from the repository root in an
existing uv environment with igraph 0.11.8, numpy 2.5.4 and tqdm 4.70.1.

```sh
PYTHONPATH=third_party/hipporag uv run --offline --no-project --python .venv/bin/python python -B - <<'PY'
from graph_reference import HippoRAGGraphReference
from igraph import Graph
import numpy as np
control = HippoRAGGraphReference()
control.graph = Graph(n=8, edges=[(0,1),(0,2),(1,3),(2,3),(3,4),(1,5),(2,5),(4,6)])
control.graph.es["weight"] = [3.,3.,1.,1.,2.,4.,4.,1.]
control.node_name_to_vertex_idx = {str(i): i for i in range(8)}
control.passage_node_idxs = list(range(8))
for seed in (0, 3, 7):
    ids, values = control.run_ppr(np.eye(8)[seed], damping=0.85)
    print(seed, [float(x) for x in values[ids.argsort()]])
PY
```

Both arms use unit reset on one vertex, an undirected weighted graph
represented natively by paired arcs, an isolate and all vertices as
passages. Native restart is 0.15. Compare scores by vertex with absolute
error at most 2e-11, preserving every strict reference ordering and allowing
4e-11 within tied groups. Reference sorting does not set native ties.
The output is a frozen PRPACK comparison only. No official extractor,
hosted Scribe, model, fallback or end-to-end latency is evaluated.

## Temporal and degree sweep

Eight cohorts each contain 1,024 passage occurrences. Cohort j is valid in
[j, j+8). Preselect at 0, 1, 3, 7, 8 and 14, then connect every eligible
passage to one seeded event in both directions. The hub degree ranges
from 1,024 to 8,192. For degree n and continuation b = 0.85, stationary
hub mass is 1/(1+b) and each leaf receives b/(n(1+b)). Require L1 error
at most 2e-10. Require bitwise replay of leaf ranks, masses, hub mass and
stopping step for original, reversed and restored input order.

All walks allow 200 updates with empirical tolerance 1e-11, 25,000 items,
5,000,000 residual-work units and no approximate answer on exhaustion.
The timer covers native single-hit query construction, walk preparation,
iteration, trace and influence construction and termination checks.
It excludes synthetic view construction and the differential oracle.
Inline payload bytes sum the occupied link, trace and influence slices.
This excludes heap indirections, allocation slack, working buffers,
indexes and host storage. Collect peak RSS separately via worker metrics.

## Index replay

From 4,096 passages of 24 tokens and eight vector dimensions, remove
the first k, revise the next k and append k new passages for k in
{1, 32, 256}. Use the same deterministic successor for each paired run.
A term uses (basis + position²) modulo 257. Coordinates use
(basis × dimension) modulo 997 divided by 997. A revised basis advances
by 113. Use the same 150,000-item index bound throughout.

For each k, alternate measurement order over four pairs. Start after
fixture generation, initial index construction and D1 change preparation.
Measure consuming advance including the complete snapshot delta recheck,
and separately measure complete cold successor construction. Stop before
assertions and destruction of the successor. Compare full index contents,
BM25 outputs for three terms and exact distances for all 4,096 passages.
No walk state is reused. Neither branch measures durable publication,
revocation fencing, transactional storage or an incremental PPR algorithm.
