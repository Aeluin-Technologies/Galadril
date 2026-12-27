# SNB generated input controls

These targets inspect the [official generated inputs](https://ldbcouncil.org/benchmarks/snb/datasets/) on disposable BuildBuddy Linux workers. There are ten independent archives across scale factors 1 and 10. The first capture records SHA-256, observed compressed and expanded byte counts and member inventories. The expected sizes in [manifest.py](manifest.py) are from the publisher's Content-Length. A length alone gives no authority to run imported software. No generated network is redistributed. Keep inventory results separate from results of an actual driver run.

```sh
bazel test --config=ci --config=ci-benchmark --nocache_test_results \
  --spawn_strategy=remote --strategy=TestRunner=remote --noremote_local_fallback \
  --test_output=all //benchmarks/eskg/snb:manifest_test \
  //benchmarks/eskg/snb:interactive_sf1_inventory \
  //benchmarks/eskg/snb:interactive_sf10_inventory \
  //benchmarks/eskg/snb:bi_sf1_inventory //benchmarks/eskg/snb:bi_sf10_inventory
```

## Compatibility

The [initial capture](https://app.buildbuddy.io/invocation/085287ef-2667-4c38-b98a-776878cd68a4) succeeded at SF1. Both initial SF10 archives exceeded available space on the workspace volume. The [SF10 retry](https://app.buildbuddy.io/invocation/17ee9c10-867a-4116-b331-eac7b858f942) used the worker scratch volume with 30,662,438,912 available bytes. Both SF10 inventories succeeded. All ten SHA-256 values are pinned for subsequent runs. These invocations contain other failed targets.

* [Interactive driver](https://github.com/ldbc/ldbc_snb_interactive_v1_driver/tree/8c6e849a60397eaced9f3cdd08b0efa430366cb9) and [PostgreSQL reference](https://github.com/ldbc/ldbc_snb_interactive_v1_impls/tree/11db98cc2ba14c33492f6c0c34e68c8be7e22e5f/postgres). The reference requests CsvMergeForeign. The timestamp columns in its DDL motivate the StringDateFormatter variant. Validate conversion against the pinned loader before accepting the input. One update stream and the matching substitution parameters accompany each initial network.
* [BI harness](https://github.com/ldbc/ldbc_snb_bi/tree/47dd38b40844ecdb0e42e5a610c369535304786d) with the composite projected foreign-key archive and its corresponding factors. Validate the generated substitutions, initial load and daily update coverage separately.

Check runner compatibility, the dataset terms and all notices before any distribution. The full [transaction and BI protocol](../../../docs/src/architecture/eskg-research/benchmarks.md) also requires driver validation, ACID controls, timed mixes and cross-validation. No inventory, diagnostic or sampled workload supplies a compliant throughput score.
