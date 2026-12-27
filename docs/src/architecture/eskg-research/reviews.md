# Independent ESKG specification reviews

Two reviewers worked independently of the five research authors and the integration lead. This record covers design decisions only. Neither reviewer certified a binary, production security or a performance result.

## Mathematics

The reviewer cleared preparation of the baseline after reading the revised [incremental specification](incremental.md), [plan](plan.md) and [workload matrix](benchmarks.md) through its final row. Isolated core work depends on freezing the executable baselines, workloads and oracles.

- A withdrawn witness can remove a boundary. Compare both histories on their common temporal refinement and compare witness-only changes even when truth bits agree.
- Freeze recording and operational cuts independently. Reject lossy conversion of points, unknowns and unbounded extents. Record the proof after production and before activation, separately from its input.
- For mixed GTFS operations keep the original on creation, account for shared services and report degenerate operations. Use a seeded permutation of five AB and five BA pairs in each custom timing cell. Keep the permutation with the samples.

## Architecture and information flow

The reviewer cleared baseline preparation and subsequent isolated core work under the [plan](plan.md), checking the pinned GOL knowledge protection and authorization flow implementation. The review covered the storage and admission design and the security-relevant benchmark rows available through the TGB section. It did not qualify the later measurement protocol.

- A single queue or visibility frontier permits a stalled hidden edit to delay an unrelated visible release. Use visibility-compatible dependency domains. Test a stalled hidden transaction holding the tenant lock against the same visible write in isolation. Compare a lock per domain under the same failures and reject observable interference.
- Bind retry identity to the verified operation, caller, grant, scope and destination. Compare payload and immutable inputs inside that namespace. Keep business deduplication independent of grants.
- The historic scan skips tombstones. Require a host check over the complete private manifest including absences, withdrawals, predecessors and selector authority at admission and release. A private retirement cannot silently suppress a visible contribution.

The implementation reviews must repeat these checks on concrete code, tests and failure traces. Any divergence, omitted permission dependency or unverified handoff blocks release.
