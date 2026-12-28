# GOL finite reasoning baseline

This private synthetic control compares the Rust GOL dependency pinned by
[the workspace](../../../Cargo.toml). It supplies no operational authority
and changes no engine. It exercises GOL's existing positive ground profile
with explicit refutation. It cannot certify a new ESKG implementation.
See the [comparison protocol](../../../docs/src/architecture/eskg-research/incremental.md)
and [review decisions](../../../docs/src/architecture/eskg-research/reviews.md).

## Reproduction

Use a pinned BuildBuddy Linux runner. Record Galadril and GOL revisions, the
resolved toolchain and flags, invocation ID, CPU, memory, storage and I/O
alongside the result. Run from the repository root in that remote job.
Do not use a local launcher to execute the benchmark.

```sh
bazel test --config=ci --config=ci-benchmark --config=release --nostamp \
  --spawn_strategy=remote --strategy=TestRunner=remote --noremote_local_fallback \
  --nocache_test_results //benchmarks/eskg/reasoning:baseline_test \
  //benchmarks/eskg/reasoning:measure_test //benchmarks/eskg/reasoning:paired
```

The test target includes hand-derived expected answers, malformed inputs,
replay and a deterministic corpus. The binary runs the corpus and emits
one CSV row per paired transition after the entire comparison succeeds.
Keep a nonzero exit, diagnostics, seed and failing prefix with the run.
Never treat a missing or partial CSV as a successful measurement.
The paired test writes `paired.csv` and `worker.json` in the private test
outputs. Child resource counters include startup and CSV output. Cgroup
counters describe the worker namespace where available. Null limits and
missing I/O statistics remain unknown.

## Frozen input and oracle

The four-node program in `main.rs` computes directed reachability by
seeding from an edge and extending with one more edge. A negative edge
supplies only its own explicit refutation. Each history starts at revision
one with no facts. Assign seed 0 through 9,999 a 14-bit mask by multiplying
by 7,919 modulo 16,384. Read its bits least significant first over positive
Edge tuples in GOL dictionary order, skipping A→B and B→D. The odd
multiplier gives 10,000 distinct populations. Denote the selected edges by P.

| Successor | CSV operation | Complete input beyond P |
| --- | --- | --- |
| 2 | population | None |
| 3 | insert | A→B |
| 4 | correct | B→D replaces A→B |
| 5 | contradict | A→B, B→D and explicit opposition to A→D |
| 6 | unchanged | Same inputs after proof recovery |
| 7 | retract_source | Remove P and opposition, retain A→B and B→D |
| 8 | delete | B→D alone |
| 9 | clear | Empty |

After revision five drop the model, reverse the supplied evidence order,
reconstruct the input and verify the saved canonical GOLE bytes. This is
an in-process restart of logical state. The evidence withdrawal models a
source removing its contributions. Neither test simulates policy revocation,
a crash, durable journals or cross-tenant delivery.

For each of 80,000 successors compare `Reference.derive` followed by
`deduction::verify` to `Model::revise`, which itself verifies the result.
Check revision, signed closure, every enabled grounding and canonical GOLE
bytes. Verify those bytes against the new snapshot. Raw trace order can
differ. The cold and revised paths share GOL code. Separate hand-derived
tests check a diamond, a cycle losing its last external root, a shorter
proof, four statuses and a changed program requiring cold evaluation.
Input rejection covers direct assertions of derived facts, duplicates,
an empty conjunction, changed tenant, revision gaps, incomplete proof,
changed proof binding and a different rule set under the old digest.
Negation by failure and aggregation remain outside the program.

## Timing scope

Each CSV row identifies a seed and operation. Each duration in nanoseconds
covers the solver and ground verification on one prebuilt snapshot.
Revision runs first when seed plus zero-based operation position is odd.
The initial build, source compilation, snapshot construction, canonical
encoding, additional proof verification, restart and output are outside
both timers. Compare by seed and operation. These single paired observations
are diagnostics. They do not meet the repeated, randomized end-to-end
qualification protocol, measure live authorization, or select a dispatcher.
