# Shared Bronze acquisition and preparation

[The Kotlin bindings](../../../services/intake-kotlin/bindings/src/ports.rs)
and [the Rust oracle](../../../services/intake/src/application/service.rs)
both depend on this Rust library. It contains no consumer loop, broker
producer, offset store or admission service. The Kotlin application and the
Rust oracle each own the sequencing in their respective runtime. Run them
against separate fixtures during comparisons. Never let both publish for a
single live notification stream.

The [Rust baseline](../../../services/intake/MIGRATION.md) uses paths at
revision `53cba3239`. Follow this mapping for the current owners.

| Operation | Source | Invariant |
| --- | --- | --- |
| Decode a notification | [notification](src/adapters/spi/kafka/notification.rs) | Decode the complete envelope before exposing individual candidates. An invalid path keeps its position among the siblings. |
| Bind storage metadata | [S3](src/adapters/spi/storage/s3.rs), [evidence](src/application/evidence.rs) | Preserve the exact validated ETag, raw resource and original Gateway marker across all phases. |
| Request admission | [Gateway client](src/adapters/spi/permits.rs) | Only Gateway can issue, revoke and complete grants. A projected grant requires additional validation by the caller. |
| Resolve the admitted source | [router](src/application/router.rs), [Registry client](src/adapters/spi/pipelines.rs) | Bypass discovery caches and reject missing, stale or competing publications before download. |
| Prepare the batch | [preparation](src/application/preparation.rs), [parser](src/application/parser.rs), [lineage](src/application/layers.rs) | Hash the entire conditional download, validate structured input, overwrite untrusted metadata and encode every row before returning a batch. |
| Select the writer | [schema](src/adapters/spi/kafka/schema.rs), [published writer](src/adapters/spi/kafka/schema/source_writer.rs) | Verify the returned Schema Registry identity against the pinned document. Deny redirects and ambient proxies. |

The consumers of this library must still check the pinned route on every
receipt, reauthorize before sending and authenticate exact frame bytes
with [the delivery contract](../delivery/lib.rs). A prepared batch alone
does not authorize any send. The input offset can advance only on terminal
outcomes for all siblings. The journal and broker do not commit atomically.

## Verification

Run the following on BuildBuddy together with the Kotlin checks.

```sh
bazel test --config=ci --config=ci-test --nocache_test_results \
  //platform/ingestion/bronze:bronze_test \
  //platform/ingestion/bronze:redpanda_test \
  //platform/ingestion/structured:structured_test \
  //platform/ingestion/delivery:delivery_test \
  //services/intake:intake_test //services/intake:pipeline_integration_test \
  //services/intake:redpanda_test //services/intake-kotlin/bindings:bindings_test
```

The [preparation contracts](src/application/preparation/contracts.rs) exercise
the pinned router, conditional read, CSV and JSON projection, authoritative
lineage and whole-batch rejection. A late Schema Registry outage remains
retryable even after earlier rows encoded successfully.

The [Redpanda fixture](tests/redpanda.sh) starts an isolated Docker broker
and Schema Registry on loopback. Its test-only producer round-trips the
real mail schema and two immutable SignalProbe revisions sharing a fullname
and topic. Running `:source_writer_test` alone skips both fixture cases.
This fixture establishes writer and projection behavior. Offset handling,
live admission, authenticated delivery and receipt verification need their
own service and Vision tests.
