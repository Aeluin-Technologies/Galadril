# Interactive v1 PostgreSQL development controls

These private controls run the [LDBC driver](https://github.com/ldbc/ldbc_snb_interactive_v1_driver/tree/8c6e849a60397eaced9f3cdd08b0efa430366cb9) against the [PostgreSQL implementation](https://github.com/ldbc/ldbc_snb_interactive_v1_impls/tree/11db98cc2ba14c33492f6c0c34e68c8be7e22e5f/postgres) in a disposable Linux VM. They measure the reference system only. No Galadril data, production secrets, workload payloads or binaries are required in the repository.

```sh
bazel test --config=ci --config=ci-benchmark --nocache_test_results \
  --spawn_strategy=remote --strategy=TestRunner=remote --noremote_local_fallback \
  --test_timeout=18000 --test_output=all \
  //benchmarks/eskg/snb/interactive:inputs_test \
  //benchmarks/eskg/snb/interactive:compile_and_start \
  //benchmarks/eskg/snb/interactive:development_sf1 \
  //benchmarks/eskg/snb/interactive:development_sf10
```

The separate `inventory` target only records release lengths and SHA-256 digests. Review changes against upstream before updating [software pins](inputs.py). The development targets enforce every pin before extraction. They compile both source trees with Temurin 8 and use the pinned Java dependencies directly, including the newer source driver in place of the implementation POM’s published dependency. PostgreSQL runs as an unprivileged process on loopback with ephemeral SCRAM credentials. The [Zonky Linux binary](https://github.com/zonkyio/embedded-postgres-binaries) replaces the reference Docker deployment. The legacy dependency set belongs in isolated experiments only.

Each scale uses its [verified initial network, substitution parameters and single update stream partition](../manifest.py). The loader follows [upstream SQL order](https://github.com/ldbc/ldbc_snb_interactive_v1_impls/blob/11db98cc2ba14c33492f6c0c34e68c8be7e22e5f/postgres/scripts/load.py), relocates server COPY paths to scratch and discards CSVs after their last use. Each phase gets a fresh database with constraints, indexes and ANALYZE. The three upstream configurations generate a validation file, validate it on a reload, then run the mixed benchmark. The runner requires an explicit validation pass and empty mismatch files. Self-replay checks reproducibility within this implementation. Cross-validation requires an independent reference.

The development mix uses one thread, time compression ratio 0.001, 100 warm-up and 250 requested measurement operations with all 29 operation types enabled. JSON reports observed operation counts, nearest-rank execution latency in milliseconds, the actual execution window and starts at least one second late. The [driver result reporter](https://github.com/ldbc/ldbc_snb_interactive_v1_driver/blob/8c6e849a60397eaced9f3cdd08b0efa430366cb9/src/main/java/org/ldbcouncil/snb/driver/ResultReporter.java) accepts an implementation-defined integer. The pinned PostgreSQL list and singleton handlers supply their result count. The check requires a nonnegative read count, zero for writes and a recognized operation. The database insert delta includes warm-up. Sparse types can be absent. Preserve the observed counts when comparing runs.

Follow the [SNB specification](https://arxiv.org/pdf/2001.02299v11) and [full protocol](../../../../docs/src/architecture/eskg-research/benchmarks.md) separately for ACID, independent validation, concurrency, retries, mix coverage, scheduled-start compliance and sustained measurements. A short run cannot establish those criteria or an audited throughput score.

Retain the Apache-2.0 notices for the [driver](https://github.com/ldbc/ldbc_snb_interactive_v1_driver/blob/8c6e849a60397eaced9f3cdd08b0efa430366cb9/LICENSE.txt) and [implementation](https://github.com/ldbc/ldbc_snb_interactive_v1_impls/blob/11db98cc2ba14c33492f6c0c34e68c8be7e22e5f/LICENSE.txt). Dataset, JVM, PostgreSQL and library terms are separate. No distribution rights for the [generated datasets](https://ldbcouncil.org/benchmarks/snb/datasets/) are assumed.

## Coverage and timing

Use the same remote flags with `//benchmarks/eskg/snb/interactive:coverage_sf1` and `//benchmarks/eskg/snb/interactive:coverage_sf10` to request 20,000 measurement operations. These targets keep the upstream frequencies, substitution parameters, one update partition, thread count, warm-up, validation steps and compression ratio. A coverage test fails if any of the 29 operation types is missing from its measured log. Dependent operations can increase the actual count.

Read `starts_within_target` separately. It requires at least 95% of observed starts to be less than 1,000 ms late. Exact counts decide the threshold. A green coverage test with this field false still fails the timing criterion. A positive timing result in a short measurement window does not qualify a sustained run.

The initial SF1 development run observed 255 operations across 26 types. Queries 6 and 9 and the person insert were absent. Seventeen starts were at least one second late, with a maximum delay of 4,945 ms. Only 93.3% met the timing threshold over the 5,210 ms observed window. Keep this failure separate from the longer diagnostic.

The first SF10 development run loaded the initial snapshot and constraints on 30 GB scratch. PostgreSQL then exhausted temporary file space while generating validation parameters, with 8.96 GB free before that phase. No SF10 validation or timing claim follows from that run. SF10 targets subsequently request 90 GB for temporary query data.

### Frozen run at `0551481cc`

SF1 passed validation and exercised all 29 types over 20,014 measured operations, including 1,626 complex reads, 14,004 short reads and 4,384 updates. The mix included three new people and 76 friendships. PostgreSQL recorded 5,354 inserted rows including warm-up. Timing still failed. There were 1,621 late starts, with 91.9% on time and a maximum delay of 255,672 ms over a 275,813 ms window.

SF10 loaded constraints with 69.86 GB free, then exceeded the 1,200-second subprocess limit during validation parameter generation. No validated SF10 measurement resulted. A separate retry configuration allows 3,600 seconds each for generation and validation on SF10 and raises per-operation PostgreSQL `work_mem` from 32 to 128 MB on that scale. The coverage measurement budget remains 5,400 seconds. These are execution limits, independent of the timing criterion.
