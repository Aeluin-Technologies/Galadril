# Pre-engine controls on 1caa47625b5f4511d33efb769e6a300b448d4aec

[BuildBuddy 085287ef](https://app.buildbuddy.io/invocation/085287ef-2667-4c38-b98a-776878cd68a4) ran the frozen input controls before restoring the core. The invocation failed. The [event summary](targets.jsonl) records 34 remote tests, 30 passes and four failures. Each label ran once with test-result reuse disabled. Build inputs could use the remote action cache. The numbers under this directory apply only to this revision. A later successful retry cannot turn an earlier failure into a pass.

```sh
bazel test --config=ci --nostamp --spawn_strategy=remote --strategy=TestRunner=remote \
  --noremote_local_fallback --nocache_test_results --keep_going --test_output=all \
  --remote_timeout=3600s --test_timeout=-1,-1,1200,4800 \
  //benchmarks/eskg/... //benchmarks/eskg/reasoning:paired \
  //benchmarks/eskg/gtfs:madrid //benchmarks/eskg/tgb:{github,polecat}_replay \
  //benchmarks/eskg/graphalytics:{patents,fixtures,kgs,datagen,graph500}_control \
  //benchmarks/eskg/snb:{interactive,bi}_sf{1,10}_inventory
```

Bazel 9.3.0 used the Linux x86-64 platform, fastbuild and the workspace dependency locks. See [worker properties](../../worker.bzl) for the public inputs. The paired solver test reported AMD EPYC, four CPUs in its affinity set, kernel 6.18.57 and a 2,510,086,144-byte workspace filesystem. It reported no memory quota. Other actions may use different machines. Missing resource counters are unknown. This invocation cannot establish the requested 8-vCPU, 32-GiB performance envelope. The individual action logs and the full storage query plans remain with the invocation. The private resource summaries below exclude production data.

## Observations

- [Reasoning](reasoning.json) covers 10,000 synthetic populations and 80,000 successful prefix checks, with 10,000 in-process certificate recoveries. The child used 65.41 user CPU seconds and 22,824 KiB peak RSS. Median paired revised minus full costs were +36,865.5 ns for correction and +5,264 ns for source withdrawal. Insertion and deletion had negative median differences. Keep the two slower cases. They argue for measuring affected shape, checking a cold fallback and charging its costs before enabling dispatch. No comparison to an independent engine is included here.
- [Migrated storage](storage.json) ran PostgreSQL 18.7 and AGE 1.8.0 with fsync and synchronous commit enabled. On ten tenants with 32 events each, SQL and AGE agreed on the complete ordered one-hop and two-hop answers. First observations are not verified cold reads. Over 100 warm reads the respective one-hop p95 values were 17.996 and 0.863 ms. Two-hop p95 values were 12.900 and 5.373 ms. The shared tenant lock timed out behind a stalled hidden writer. The domain lock preserved the expected visible output. The database grew by 1,048,576 bytes. Cluster WAL advanced by 11,332,456 bytes. Neither quantity measures physical writes by an individual transaction.
- [Madrid raw seed](madrid.json) contains 86 rules, 390,225 distinct triples, all 30 nonempty query results as counts and digests, and 28 successor projections over three feed types. Percentages that round to zero remain visible. These are source projections. Full successor query comparisons, the generated scales and all distributions are separate controls.
- [TGB](tgb.json) accounts for every source occurrence in both real datasets. Three split checkpoints per dataset were replayed. The first 10M GitHub events include 3,690,620 distinct endpoints. Durable bitemporal capacity, authorization and link prediction are outside this source-only run.
- [Graphalytics](graphalytics.json) separates reading reference domains from computing independent SciPy results. The primary patent graph failed the strict edge-count check and graph500-23 failed strict orientation. Retain the discrepancy diagnostics before interpreting any retry.
- [SNB](snb.json) records initial inventories, including partial capture at SF10. Both SF10 initial networks exceeded the workspace disk. Allocate the worker scratch volume separately and retain checksums. Neither Interactive nor BI throughput was measured.

IncRML's four offline tests used controlled fixtures. Public Zenodo access remained unavailable on these workers. No IncRML release cost or source-level speedup follows. The [research matrix](../../../../docs/src/architecture/eskg-research/benchmarks.md) specifies the remaining qualification gates.
