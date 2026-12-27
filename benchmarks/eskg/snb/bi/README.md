# Generated SNB Business Intelligence controls

Run the [LDBC SNB BI workload](https://ldbcouncil.org/benchmarks/snb/bi/) as
an internal, unaudited DuckDB compatibility experiment. These networks are
generated. The [reference kit at 47dd38b4](https://github.com/ldbc/ldbc_snb_bi/tree/47dd38b40844ecdb0e42e5a610c369535304786d)
uses DuckDB for parameter generation. Its relational engine is Umbra. This
adapter runs its PostgreSQL-dialect SQL in the repository's pinned DuckDB.
No licensed Umbra binary is downloaded or required. Withhold performance
scores and all ESKG comparisons until independent verification.

## Acquisition and custody

* Use the [dataset catalogue](https://ldbcouncil.org/benchmarks/snb/datasets/)
  and [locked BI archive pairs](../manifest.py). The composite projected FK
  snapshot archive includes static, dynamic and daily update files. Each
  scale's matching Parquet factors feed all 34 parameter generation steps.
  Initial compressed and expanded byte evidence is in the
  [inventory notes](../README.md). The worker checks size, SHA-256, layout,
  member count and total member bytes. CSV members remain gzip compressed.
* The [source archive](https://codeload.github.com/ldbc/ldbc_snb_bi/tar.gz/47dd38b40844ecdb0e42e5a610c369535304786d)
  is 112,380 bytes with SHA-256
  `8c346bdb955fe42555b277e79b1bc1a2b7611b491c9ac18bbcdc44742e15583f`.
  Only pinned SQL templates are read. Check the [Apache 2.0 license](https://github.com/ldbc/ldbc_snb_bi/blob/47dd38b40844ecdb0e42e5a610c369535304786d/LICENSE.txt)
  and [NOTICE](https://github.com/ldbc/ldbc_snb_bi/blob/47dd38b40844ecdb0e42e5a610c369535304786d/NOTICE.txt),
  copyright 2020–2026 Linked Data Benchmark Council. Retain the original
  notices and identify any changes when distributing derived software.
  The catalogue does not establish uniform redistribution terms for
  generated networks. Keep archives and database files on disposable workers.
* DuckDB and PyArrow wheels use workspace locks. The run log includes the
  effective DuckDB version. Keep the Git revision, BuildBuddy invocation,
  action digests, Linux image digest, actual memory and CPU quotas, kernel,
  scratch capacity and cache status with every measurement.

## Reproduce

Use the authorized remote configuration from the workspace root. Choose
one data target per worker. The SF10 database and spill require the larger
`/tmp` Firecracker volume. A 30 GB worker disk estimate is requested. The
database uses four threads, a 4 GB DuckDB memory setting and a 7 GB temporary
spill limit. Those database settings do not enforce a process RSS ceiling.
Factor generation uses one thread. External extension installation is disabled.

```sh
bazel test --config=ci --config=release --config=ci-benchmark \
  --nocache_test_results --spawn_strategy=remote --strategy=TestRunner=remote \
  --noremote_local_fallback --test_output=all \
  //benchmarks/eskg/snb/bi:control_test //benchmarks/eskg/snb/bi:sf1_prepare
```

Replace the second label with each target below, for SF1 and SF10 separately.

| Suffix | Work |
| --- | --- |
| `sf1_prepare`, `sf10_prepare` | Verify each archive, inspect relation headers, generate substitution files, execute empty-schema DML and bind all 28 query variants with EXPLAIN. |
| `sf1_projection`, `sf10_projection` | Reconstruct four dynamic node tables per day across the first two days independently of initial load, checking distinct IDs, edge multiplicities and projected row counts. |
| `sf1_sample`, `sf10_sample` | Full load, 29 and 30 November 2012 write batches and one parameter per variant each day. |
| `sf1_power`, `sf10_power` | Full load, first day of writes and 30 sequential parameters for every variant, 840 reads. |
| `sf1_throughput`, `sf10_throughput` | Same first day followed by complete sequential daily batches until the phase exceeds 3,605 seconds. Use `--test_timeout=14400`. Failing to reach the horizon within the 33 available days fails the action. |

The schedule follows the [reference driver](https://github.com/ldbc/ldbc_snb_bi/blob/47dd38b40844ecdb0e42e5a610c369535304786d/umbra/benchmark.py)
without warm-up. Substitute rows cycle in file order as in that driver.
Use substitution file digests to detect differences across runs. Result
JSONL files in the Bazel test outputs retain variant, row ordinal, execution,
wall and CPU nanoseconds, row count and ordered response SHA-256. A failure
interrupts the variant and fails the run. Each individual read has a 90 s
interrupt and 10,000 row limit. The log separates initial load, daily requests,
precomputation and database bytes. Daily wall time includes commit and
checkpoint. Full-day times also include integrity checks and capture.

## Adaptations and limits

The projected FK archives store each reference separately. The adapter joins
four static and four dynamic node types to their keyed edges, reversing the
Forum-to-Post edge when filling the post's containing forum. It requires the
change in destination row count to match both the staged and copied node counts and each comment to have exactly one
parent. The schema enforces mandatory references on the constructed rows.
The eight official delete request families drive removal. Associated projected
FK deletion records describe the same removals and do not enter a second time.

The adapter binds parameter values separately, including lists and the Q17
hour interval. All typed IDs bind as BIGINT to keep recursive queries from
inferring a narrower type for a small starting ID. It renders Q3 and Q4 result timestamps as UTC milliseconds
in SQL, matching the reference wire format. It removes Umbra storage directives and optimizer hints,
and omits the large Message primary key index. Check that the row count
increase equals supplied posts plus comments after every recursive load.
Load both friendship directions, merge likes and tags, and refresh the four
reference auxiliary relations.

The [reference loader](https://github.com/ldbc/ldbc_snb_bi/blob/47dd38b40844ecdb0e42e5a610c369535304786d/umbra/load.py)
writes merged message tags. The [deletion script](https://github.com/ldbc/ldbc_snb_bi/blob/47dd38b40844ecdb0e42e5a610c369535304786d/umbra/dml/apply-deletes.sql)
targets separate tag tables and repeats descendant traversal after message
removal. The adapter stages all doomed posts and comments once before deleting
their merged tag and like edges. It also deletes forum tags for retired forums.
It checks for dangling message parents, likes and message or forum tags. A
single transaction wraps the day's writes and auxiliary refresh.

These are explicit dialect and maintenance changes. Source integrity checks
and output digests alone cannot establish official answer equivalence. The
official two-engine cross-validator, ACID checks, concurrent streams, pricing,
audit and reference-system scoring are separate requirements. No instrumented
execution here establishes any of them.

## Independent SF10 answer control

The [pinned catalogue](https://github.com/ldbc/ldbc_snb_bi/blob/47dd38b40844ecdb0e42e5a610c369535304786d/snb-bi-pre-generated-data-sets.md#validation-parameters)
links to [Umbra validation output](https://datasets.ldbcouncil.org/bi-pre-audit/output-sf10-validation-umbra.tar.zst)
for SF10. The first remote inventory recorded 333,971 compressed bytes,
SHA-256 `b491c73deb27c53cb8a98a57c06f3fa7d71a298f1b7a34c5a80d076f7bc93dd6`,
12 files and 3,660,321 expanded bytes. `reference_inventory_test` is a
discovery action. It reads metadata from the published answers and separate
substitution archive. Only the pinned answers feed the comparison.

* `reference_test` exercises ordering, exact integral identity, float
  tolerance, result shape and parameter validation.
* `sf10_reference_prepare` verifies the validation archive and checks each
  archived parameter dictionary against the typed names from the generated
  SF10 header. The per-variant `aligned_power_inputs` count reports exact
  string agreement at the same ordinal. Differences limit transfer of the
  correctness evidence to the generated power workload.
* `sf10_reference` repeats that preflight, loads the graph, commits the
  first day and runs 30 cases for each variant with the **archived**
  parameter values. It compares all ordered rows in the
  [reference column order](https://github.com/ldbc/ldbc_snb_bi/blob/47dd38b40844ecdb0e42e5a610c369535304786d/common/result_mapping.py).
  Integral, Boolean and text cells must agree exactly. Floating-point
  answers use absolute tolerance 0.00001 and zero relative tolerance.
  Report mismatches by zero-based ordinal. The run fails on any discrepancy.

The comparator is independent of the timed run and does not execute the
[official validator](https://github.com/ldbc/ldbc_snb_bi/blob/47dd38b40844ecdb0e42e5a610c369535304786d/scripts/cross-validate.py).
Archive publication does not identify a source revision for the producing
Umbra run. Record discrepancies even if version drift is suspected. The
catalogue lists no corresponding SF1 validation archive.
