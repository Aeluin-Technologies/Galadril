# Incremental support materialization

Local profile for the D3 owner port. A logical influence represents a
member of a justification already supplied by an authorized solver. D3 may
partition these edges by exact consumer and group, but cannot infer a conclusion
or treat competitors and control reads as optional premises.

For admitted manifest E let G(c,g) contain exactly the logical edges in E for
consumer c and group g. Preserve complete influences including occurrence,
input revision and site. Enumerate members by site, then occurrence, then
input. Expose no empty groups. Other kinds stay mandatory in the full index.
The optional owner output SupportGroups materializes this grouping alone.
The host must authenticate every mandatory dependency, verify the supplied
justifications and check authority again before release.

The trusted owner passes Work unchanged to Work<SupportGroups>::repair_groups.
Replacing its public fields violates this profile. A changed group must be
verified in full by the solver before use. Losing a conjunct does not license
a weaker proof.
Rebuild from empty when previous output is absent. Otherwise borrow the
readmitted previous groups. For each dirty consumer, remove each retired
logical member exactly once and insert each new logical member exactly once.
Reject missing removals or duplicate additions. Remove empty groups and
consumers. Share immutable unchanged groups between previous and staged
outputs. Bound all membership edits by both manifests, check cancellation
during iteration and return no partial results. A failed stage leaves the
previous generation unchanged. An owner that accepts a stale or incomplete
manifest violates the port precondition.

For a fixed (consumer, group) the update is
(G_old minus (E_old minus E_new)) union filter(E_new minus E_old).
Prove exact filtered restoration and absence after last-member removal under
complete edge differences. Compare every transition against a fresh exhaustive
grouping over the same inputs, including site changes, duplicate uses,
corrections, complete withdrawals, unchanged alternatives and control-only edits.
Measure both sparse and dense workloads including snapshot validation and
owner verification. Keep refusal limits and report unfavorable comparisons.

## Revision corpus results

Kernel 1a1875f9 and corpus cbbcf5e6, Apple M2 arm64, rustc 1.99.0
(b940084d7), edition 2024, optimized standalone Rust. The deterministic
large profile has one tenant and scope, 1,024 consumers and eight alternatives
per consumer. Each complete alternative has two sites. A shared anchor and
1,024 revision lines produce 16,384 logical edges at the initial frontier.
Correction replaces one source per step. Withdrawal alternates removal of its
whole first alternative with reinstatement under a fresh revision. Dense
changes all 1,024 sources, affecting one of eight alternatives per consumer.

Two processes each ran 100 paired steps per stream with alternating order.
No samples were dropped. Each step compared the entire result with cold
reconstruction. Both paths independently regrouped every logical input in
the fixture verifier. All 600 pairs agreed. Timings are nearest-rank
p50/p95/p99 milliseconds, including kernel validation, staging and owner
verification on preconstructed cuts. Local timing includes retiring the
previous generation. Cold timing ends before dropping the new result.
No durable I/O, authorization service or solver work was measured.

| Process | Stream | Local ms | Cold ms | Local / cold steps per timed second |
| --- | --- | --- | --- | --- |
| 1 | Correction | 19.87 / 28.73 / 39.71 | 25.85 / 36.47 / 51.15 | 46.7 / 36.0 |
| 1 | Withdrawal | 19.82 / 25.70 / 44.90 | 25.90 / 29.38 / 61.04 | 47.2 / 36.9 |
| 1 | Dense | 34.43 / 51.09 / 76.12 | 27.40 / 43.76 / 67.62 | 26.4 / 34.1 |
| 2 | Correction | 22.45 / 54.99 / 67.93 | 28.40 / 47.68 / 73.35 | 38.4 / 31.6 |
| 2 | Withdrawal | 21.77 / 31.17 / 62.16 | 27.78 / 40.30 / 53.13 | 42.4 / 33.6 |
| 2 | Dense | 39.09 / 53.92 / 103.53 | 30.91 / 38.91 / 76.56 | 23.9 / 30.4 |

Dense local medians were approximately 26% slower in both runs. Local
repair copies the group directory, retains shared groups and performs
membership comparisons on every reached consumer. Dense changes reach the
entire directory. Sparse medians improved, but process 2 correction p95
and withdrawal p99 also regressed. No adaptive crossover is justified.
The host was shared and additional checks overlapped process 2.

Process 1 passed the test in 34.04 seconds. Its time wrapper failed on a
sandboxed clock query after reporting 32.59 user and 0.24 system seconds.
Process 2 took 38.31 seconds, 35.65 user and 0.26 system seconds with
87,638,016 bytes peak RSS across the whole harness. These are aggregate
process measures. Per-path memory, lock contention, service latency and
production throughput remain unqualified.

The Bazel target `//platform/eskg/maintenance/tests:history_test` defaults to
64 consumers and 12 paired steps per stream. To reproduce the larger native
measurement from this directory, compile the exact revisions above.

```sh
out=$(mktemp -d)
rustc --edition 2024 -O --crate-name eskg_core --crate-type=lib ../core/src/lib.rs -o "$out/libeskg_core.rlib"
rustc --edition 2024 -O --crate-name eskg_maintenance --crate-type=lib src/lib.rs --extern eskg_core="$out/libeskg_core.rlib" -o "$out/libeskg_maintenance.rlib"
ESKG_HISTORY_PROFILE=large rustc --edition 2024 -O --test tests/history/corpus.rs -L "$out" --extern eskg_core="$out/libeskg_core.rlib" --extern eskg_maintenance="$out/libeskg_maintenance.rlib" -o "$out/history"
/usr/bin/time -l "$out/history" --nocapture
```

The grouped repair lemma in `proofs/reachability.rs` assumes exact prior
membership and coverage of every changed group by the dirty set. It proves
restoration, survival of unchanged inputs and absence after last-member
removal. Neither Rust collection correctness nor solver validity follows.
