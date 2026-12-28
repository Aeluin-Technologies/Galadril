# ESKG reception record

This review covers the private core, the bounded incremental engine and
the qualification harness. The next integration phase owns live consumer
wiring and service rollout. No test fixture, pull request or measurement grants
deployment authority.

| Change | Base | Responsibility |
| --- | --- | --- |
| [#260](https://github.com/Aeluin-Technologies/Galadril/pull/260) | [#229](https://github.com/Aeluin-Technologies/Galadril/pull/229) | Existing code audit, reference controls, model, time, provenance, admission and access controls |
| [#261](https://github.com/Aeluin-Technologies/Galadril/pull/261) | #260 | Checked incremental GOL components, historical explanation and durable publication |
| [#262](https://github.com/Aeluin-Technologies/Galadril/pull/262) | #261 | Qualification, access and recovery regressions, consumer contracts, adverse outcomes |

Review the three diffs in order. The first inherits the remote execution
configuration from an existing branch. Revalidate the actual combined
tree after any change of base. Read the [initial controls](../1caa47625/README.md),
[experiment ledger](README.md), [post-review evidence](review.md) and
[capacity report](capacity.md) separately from GitHub workflow status.
The version of a measurement is the full SHA inside its evidence file.

## Qualification outcome

The [development ledger](README.md) contains 47 BuildBuddy invocations
and 480 uncached remote test attempts across multiple revisions. Of these,
449 passed and 31 failed. Repeated controls count again, so these totals
are an inventory and cannot be interpreted as a success rate. The initial
34 pre-engine tests and GitHub workflow jobs are recorded separately.

| Workload | Observed outcome | Limit for acceptance |
| --- | --- | --- |
| [Madrid](review.md#madrid) | All 28 scale 100 CSV changes and nine additional base distributions completed. All 840 scale 10 segment pairs agreed. | Native SQL and two mixed profiles differed from CSV on returned values. Scale 10 deletions at nominal 25% missed the cost target. |
| [IncRML](review.md#incrml) | Selected projections completed for BlueBike, NMBS, KMI and VVC. | Two ALL source comparisons failed. The KMI cohort missed its minimum. BlueBike and NMBS missed several time, CPU or storage objectives. |
| [SNB Interactive](review.md#snb-interactive) | SF1 covered 29 operation types with 91.9% punctual starts. | SF1 missed 95%. SF10 exceeded both validation generation limits. |
| [SNB BI](review.md#snb-business-intelligence) | SF10 matched 840 archived day-one answers and reached the duration target in a separate run. | SF1 exhausted its input early. No audited score. |
| [Graphalytics and TGB](review.md#graph-and-temporal-reference-controls) | Larger graph references and returned temporal heads agreed with their oracles. | Graph traversal and historical playback provide separate evidence. Neither measures predictive quality. |
| [Capacity](capacity.md) | Three projections completed all 24 latency cells within p95 limits. | The latest cache protocol timed out after 20 cells. Two-hop outliers and the resource envelope remain open. |

## Acceptance matrix

| Requirement | Evidence and scope | Remaining boundary |
| --- | --- | --- |
| 1. Existing implementation | [Audit](../../../../docs/src/architecture/eskg-research/audit.md) and recovery of the earlier Rust core | Keep the prior stores and consumer paths until migration is independently reviewed. |
| 2. Research | [Study plan](../../../../docs/src/architecture/eskg-research/plan.md), five reports and [independent specification reviews](../../../../docs/src/architecture/eskg-research/reviews.md) | No RDFox run or comparative license entitlement. Retain the [comparison limits](../../comparison/README.md). |
| 3. Typed model | [GOL host](../../../../platform/eskg/gol) and verified issuer fixtures | Contracts bind the existing compiler and authority. A proposal grants no factual status. |
| 4. Provenance | Full alternative proof occurrences, reverse references and signed GOL explanations at a fixed commitment | Preserve every control and denied alternative at the host. A digest alone cannot establish source custody. |
| 5. Time | Four clocks, historical and corrected cuts, boundaries and exact TGB heads | Aligned clocks and producer-specific semantics still require admission at the source. |
| 6. Events and relations | N-ary roles, repeated occurrences and independent identifiers in compiled fixtures | No automatic identity merge or split. |
| 7. Incremental equivalence | 10,000 mixed histories and independent full reconstruction at every tested prefix | Finite signed rule fragment in one closed component. No general absence inference or cross-component atomicity. |
| 8. Removal and revision | Grounded recursion, retirement, opposing reports, changed evidence, credential withdrawal and program replacement | Rebuild a component on a definition or archive change. The verifier still checks the full component. |
| 9. Public workloads | Madrid, IncRML, SNB, Graphalytics and TGB records, including failed attempts | The different adapters measure different layers. No LDBC-compliant score, link prediction score or complete replication of IncRML. |
| 10. Performance | Per-method results, four-rotation source controls, paired segment trials, storage and tail latencies | Several IncRML gates fail. The measured capacity guest exposed 11 CPUs. The precise 8-vCPU, 32-GiB envelope and uncached backing reads are unverified. |
| 11. Isolation | Ten tenants, two domains per tenant, historical and live guards, forced RLS, real SpiceDB removal and Cedar policy replacement | Host authorization, concurrent revocation and release must share an effective fence for deployment. Timing and saturation remain outside the observed-content tests. |
| 12. Recovery | 100 client deaths, ten forced database stops across 100 stalled operations, duplicate retries and concurrent conflicts | Same disk, same operator, no failover. Pending work may require reconciliation after an epoch change. |
| 13. GOL | [Maintenance contract](../../../../platform/eskg/gol/MAINTENANCE.md) and [PostgreSQL host obligations](../../../../platform/eskg/postgres/README.md) | Explicit installation only. No automatic migration or new service. |
| 14. Future clients | [Consumer contracts](../../../../docs/src/architecture/eskg-research/consumers.md) | Integrate Gateway, Vision, Scribe and Pengolo in the next phase. Evaluate Amarth and LI-ESKG against that integration. No changes were made to those engines or the GOL repository. |
| 15. Review | Three stacked changes with signed, attested commits. Static reviews covered mathematics and security at specification and implementation stages. | Human acceptance, merge and production changeover remain separate decisions. |

## Independent implementation review

The mathematical reviewer required a symmetric commitment cost, balanced
publication order, an exact TGB occurrence oracle and a corrected direction
for paired ratios. The final pass independently reproduced all 42 reported
IncRML ranges. It also checked the intermediate Madrid cut and the separate
file readers for full, explicit and implicit publication. Revision 57b10a082
adds a regression for timestamp ties below the latest station instant.

The security and architecture reviewer required admission and clock checks,
historical scope validation, two-phase evidence loading, post-lookahead
authorization, sibling-domain isolation and verification of the database
frontier across restart. The review through a48004d06 identified no further
blocking defect in those changes. The test authority keeps its approved
command, expected receipt, original program and input cut in memory. Those
inputs remain essential for independent recovery.

## Decision boundary

The results support review of the private implementation. They do not
establish a production service-level objective or prove independence from
resource contention. Keep the candidate private until consumer admission,
retained source custody, policy fencing, cross-replica continuations,
delivery and reconciliation have their own acceptance evidence. Do not
attribute control-engine timings to certified inference.
