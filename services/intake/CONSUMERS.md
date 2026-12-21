# Intake integration contracts

## Goal 2 integration

The [Camel candidate](../intake-kotlin/README.md) depends on the same
authorities and raw store as the reference. Consult the
[shared source map](MIGRATION.md#goal-2-ownership) and
[wire changes](WIRE.md#goal-2-wire-changes) alongside the dated audit.

- [Gateway](../gateway/src/adapters/inbound/graphql/permit.rs) must support
  contract 2 for the candidate. Legacy Rust still requests the original
  receipt. Neither producer can infer permission from Registry publication,
  storage presence or the GOL projection.
- [Connector validation](../intake-kotlin/bindings/src/ports/destinations.rs)
  accepts specific paired Registry and Gateway endpoints, one broker,
  schema endpoint, bucket, region, storage endpoint and notification topic.
  The local pair accepts `galadril-e2e` or `galadril-pipeline`. The cluster
  pair requires `galadril-pipeline`. The Rust default `intake-service`
  is outside this set. Confirm actual group and offset continuity before
  any switch. A different group can replay the log independently.
- [Vision ingress](../../platform/vision/rust/src/adapters/kafka/ingress.rs)
  supports signed legacy Avro and the restricted binary CloudEvents Avro
  profile. Schema-less JSON remains incompatible. Preserve downstream
  authorization, writer resolution and effect idempotency for both formats.
- [End-to-end targets](../../tests/e2e/BUILD.bazel) select an Intake image
  per fixture via [pipeline_test.bzl](../../tests/e2e/pipeline_test.bzl).
  Compare the Rust reference, JVM and native candidate in isolated runs.
  Shared Rust parsing and encoding make independent malformed-input and
  receiver tests necessary even when outputs agree. The presence of these
  targets gives no result for a run or evidence of a production switch.

## Goal 1 audit (2026-12-21)

This audit follows the Rust executable at `53cba3239`. References are
repository-relative paths and starting lines at that revision. They describe
source and test assertions. They do not establish which images, permissions,
bucket rules, plugins or topic settings are live.

## What completion means

| Observable event | What the next participant may conclude | What still needs confirmation |
| --- | --- | --- |
| Gateway returns the completed upload key | The upload client can identify the promoted object. | A notification reached Kafka and Intake accepted that object. |
| Intake commits a notification offset | Processing of that Kafka message returned successfully, possibly by skipping or refusing delivery. | Which records were sent and whether Vision accepted any of them. |
| Gateway records `Published` | Intake confirmed publication to Gateway. | The notification offset committed and each downstream effect completed. |
| Vision settles a raw offset | Ingress requested an asynchronous commit after publication or a classified rejection. | The broker persisted that commit, a worker completed and a sink accepted the result. |

These events can overlap. Vision can redeem a locator while Gateway still
records `Publishing`. Neither consumer offset is a transaction covering S3,
the upload journal, both Kafka streams and scientific execution.
See `services/gateway/src/application/usecases/uploads.rs:973`,
`services/gateway/src/application/usecases/gol/host/delivery.rs:28`,
`services/intake/src/adapters/spi/kafka/consumer.rs:183` and
`platform/vision/rust/src/adapters/kafka/ingress.rs:606`.

## From upload to notification

1. **Clients select a destination through Gateway.** Dashboard completion
   occurs in `front/dashboard/app/services/ingestion.ts:184` and
   `front/dashboard/app/composables/usePipelineCatalog.ts:348`. The plugin
   client builds a checksum-bearing declaration, requests staging, uploads
   to the approved storage origin and completes through GraphQL
   (`platform/plugin_runtime/src/galadril_plugin_runtime/ingestion.py:120`,
   lines 155, 228 and 272). Preserve the request identity on retry. An
   extension that writes directly to a raw bucket bypasses the journal
   creation needed for admission. See `plugins/README.md:102` for the
   listener checkpoint contract.
2. **Gateway owns route and object admission.** Gateway projects published
   ingestion declarations after checking pipeline execution, filters by
   requested route and group, and binds supported formats. Secondary sources
   are omitted from ordinary discovery. Attachment-only sessions cannot
   independently start a delivery. See
   `services/gateway/src/application/usecases/gol/ingestion.rs:480`,
   `platform/registry/src/domain/ingestion/publication.rs:251` and
   `services/gateway/src/application/usecases/uploads.rs:842`.
   Promotion inspects staging, revalidates the session, records admission
   and finalizes storage before completion of the audit and journal update
   (`services/gateway/src/application/usecases/uploads.rs:592`, lines 680–737).
   A copy event can therefore race the admission decision.
3. **RustFS sends candidate events.** The Docker stack configures a queued
   webhook at `/events`. The bridge posts the event to Redpanda topic
   `s3-notification` with idempotent writes and single-message batches.
   The intended acknowledgement order is Kafka before the HTTP response
   (`infrastructure/docker/s3.yaml:20`,
   `infrastructure/docker/s3-notifications.yaml:1`). Check the bucket's
   notification subscription separately. A configured endpoint alone
   cannot show which bucket sends events. The fixture explicitly installs
   an object-created rule in `tests/e2e/test_s3_notifications.py:218`.
4. **Intake consumes a whole notification.** It uses the configured group,
   earliest reset and manual commits. Creation records are URL-decoded,
   scope markers and lakeFS internals skipped, and sibling errors collected.
   A failed message ends the run before the synchronous commit. A restart
   can revisit already successful siblings. Malformed JSON can repeatedly
   block progress. A Kafka message without a payload bypasses the handler
   and reaches commit (`services/intake/src/adapters/spi/kafka/consumer.rs:141`,
   lines 183–245 and 250–306). Broker receive errors follow a different
   path with a one-second delay.

The store must support ListObjectsV2, HEAD and conditional GET on the
configured bucket. Startup lists the bucket. A missing object requires
confirmation by prefix listing, so a similarly named surviving key can
keep the event retryable. Preserve quoted ETags, metadata and immutable
raw keys across storage migrations. Strong consistency after deletion
and permanent key non-reuse are operator assumptions
(`services/intake/src/adapters/spi/storage/s3.rs:84`, lines 98, 154 and 189,
`services/intake/README.md:29`).

## Admission and deployment selection

**Gateway and GOL.** The authenticated POST to
`/internal/ingestion/permit` maps refusal to 204, retry to 409, service
errors to 503 and failed workload authentication to 401. A grant carries
pipeline, revision, source and the phase-specific admission field
(`services/gateway/src/adapters/inbound/graphql/permit.rs:17`, line 59).
Gateway looks up the journal by tenant and object. It compares object
evidence and origin, handles a still-promoting object or competing lease,
resets interactive MFA, refreshes the hour, checks identity, group and
current route equality, and reauthorizes dispatch. The explicit
`IdentityUnavailable` and `DestinationUnavailable` branches here produce
refusal. Treating every dependency-related outcome as a retry would
change delivery behavior
(`services/gateway/src/application/usecases/uploads.rs:842`).

The read phase stores a digest of a durable locator. Publication claims
and completion, or audited rejection of invalid records, update the same
session (`services/gateway/src/application/usecases/uploads.rs:946`).
Keep the original storage marker for permit requests and the returned
locator for Kafka. Gateway derives the locator from tenant, object and
delegation. The GOL host checks raw view permission, ingress floor, active
ontology generation and source revision, then resolves the transfer
symbol for Kafka dispatch
(`services/gateway/src/application/usecases/gol/host.rs:362`, line 526,
`services/gateway/src/application/usecases/gol/receipts.rs:830`).
The pipeline revision and GOL source revision identify different artifacts.
Intake does not publish GOL or independently choose a newer ontology.

**Galadril Registry.** Intake calls `ValidateTenants` and
`ListPublishedPipelines` over gRPC. Registry compiles the published
revision in runtime mode, sets the view's head to that revision, skips
retired releases and caps the result at 100. A draft head must never
replace that pin. The response lacks a truncation flag. Intake rejects a
full page for complete discovery but permits a unique exact pin within
it. A missing pin cannot authorize fallback to another pipeline sharing
the same matcher. The admitted path selects one source and checks the
declared source schema pair
(`platform/registry/src/adapters/grpc.rs:388`, line 622,
`platform/registry/src/application/registry.rs:819`,
`services/intake/src/adapters/spi/pipelines.rs:48`,
`services/intake/src/application/router.rs:125`, line 257).

**Redpanda Schema Registry.** This service supplies numeric Avro writer
IDs. It has no authority over tenant selection or publication. Two
compatibility paths must survive a change of producer.

| Source contract | Producer obligation | Vision obligation |
| --- | --- | --- |
| Mounted schema | Scan `/schemas`, register dependencies in order and reject ambiguous path aliases. | Resolve the configured schema and compare the writer name on the declared topic. An ambiguous match needs a disambiguating source hint. |
| Published source schema | Register the supplied document under `galadril-source-<sha256>`, read it back by ID, reject references and compare compiled identity. | Require the matching source hint, topic, full name, identity and structure. A pinned hint prevents fallback to a legacy name match. |

See `services/intake/src/main.rs:44`,
`services/intake/src/adapters/spi/kafka/producer.rs:134`,
`services/intake/src/adapters/spi/kafka/source_writer.rs:41` and
`platform/vision/rust/src/adapters/kafka/ingress.rs:881`.
Registry validates the authorization envelope and requires observation
identity for reference sources. Only listed inline parsers may use the
legacy fields (`platform/registry/src/domain/source_release.rs:167`).
For a concrete plugin example the utils overlay mounts the same
`email.avsc` in both workloads
(`infrastructure/docker/utils-email.yaml:100`,
`plugins/utils/deploy/intake-schema.yaml:10`,
`plugins/utils/deploy/vision-schema.yaml:10`). A published document can
work without a host file as exercised in
`platform/vision/rust/tests/unit/ingress/source_release.rs:12`.
The utils schema is also test data in `services/intake/BUILD.bazel:49`.
This dependency does not imply execution of plugin code by Intake.

## From raw topic to worker

1. Rust Vision subscribes using a publication snapshot. It refreshes every
   five seconds, retaining the previous snapshot on periodic discovery
   errors. For a received identity missing from that snapshot it attempts
   another lookup before dispatch. Failure of that lookup propagates.
   A new topic still needs discovery before it can be consumed
   (`platform/vision/rust/src/main.rs:747`, lines 772–817).
2. Ingress resolves publication headers, checks the delivery MAC before
   decoding, loads the writer by ID, rejects trailing datum bytes, selects
   the source and normalizes the record. It separates the admission from
   observation data before creating entry commands
   (`platform/vision/rust/src/adapters/kafka/ingress.rs:320`,
   `platform/vision/rust/src/application/ingress/observation.rs:67`, line 129).
   Reframing a payload or changing the topic, key or publication in a
   forwarding service can invalidate a previously valid record.
3. Gateway restores a process-local admission only for the matching entry
   object, tenant, pipeline revision, block, symbol and locator digest.
   A temporary return to `Admitted` yields unavailable. A mismatched
   delivery or obsolete route can be retired. Publishing and published
   sessions still require current policy. Downstream blocks require their
   own lineage (`services/gateway/src/application/usecases/gol/host/delivery.rs:26`,
   lines 106–194).
4. Vision authorizes the scoped transfer, constructs the handoff with
   input digest where applicable, publishes a released command to its
   resource lane, then separately publishes accepted lineage. An error
   between these effects can replay a command. Invalid frames, headers,
   unknown publications, invalid records, normalization failures,
   source mismatches and retired deliveries have explicit rejection paths.
   Other errors can exit before commit. Even a rejected outcome can follow
   an earlier successful entry in the same dispatch
   (`platform/vision/rust/src/adapters/kafka/ingress.rs:102`, lines 606–655
   and 690–774).
5. Lane workers consume command topics
   (`platform/vision/rust/src/adapters/kafka/worker.rs:209`). For Python
   adapters fetching raw content with admission, pass a byte budget to
   preserve size, metadata and byte digest checks before decoding. The
   unbounded read branch returns before those checks
   (`platform/vision/src/galadril_vision/adapters/builtin.py:689`,
   `platform/vision/src/galadril_vision/connectors/s3/client.py:192`).
   Receipt of a command alone cannot demonstrate sink persistence, graph
   authorization or completion of an analytical pipeline.

## Deployment and non-regression checks

Use the effective connector configuration for bucket, notification topic,
group, brokers, schema service and Registry endpoint. The loader merges
YAML with prefixed environment overrides. The executable passes
`config.s3.bucket_notifications` to Kafka. Bare Kafka environment names
in Compose alone do not establish the running subscription
(`services/intake/src/config.rs:102`, `services/intake/src/main.rs:52`,
`infrastructure/docker/streaming.yaml:64`). Compose uses a loopback
Gateway endpoint. Kubernetes configures a single replica, the Gateway
service, separate read-only permit and delivery mounts, connector data
and schemas. Check the workload identity and route policies for the
internal POST and Registry RPCs
(`infrastructure/kubernetes/intake.yaml:12`,
`infrastructure/kubernetes/security.yaml:42`, lines 90 and 199).
Drain outstanding records before changing delivery keys as described in
`services/intake/README.md:66`. Retain schema ID resolution for all
replayable frames.

The following acceptance scenarios distinguish existing assertions from
additional qualification work. This audit did not execute the cited tests.

| Exercise | Required observations and evidence limits |
| --- | --- |
| Promote the same request twice, then change its bytes | Same key for identical replay, conflict for changed content. Observe copy notification, framed raw record, exact released inference command, notification offset advancement and process stability. Manual target `//tests/e2e:intake_vision_smoke` at `tests/e2e/BUILD.bazel:839`, `tests/e2e/test_intake_vision_smoke.py:45`. Its observer reads partition zero, checks the raw frame prefix and positive ID, and validates command coordinates and storage path. It stops on first complete evidence and cannot establish uniqueness or full raw payload equivalence (`tests/e2e/clients.py:1733`, line 1754). |
| Interrupt the webhook or send a mixed notification | Confirm the bridge delivers copy events, then check replay before a later offset advances. `//tests/e2e:s3_notifications_test` covers the bridge (`tests/e2e/test_s3_notifications.py:218`, line 264). Separate consumer tests at `services/intake/src/adapters/spi/kafka/consumer.rs:381` and line 657 exercise replay and batch isolation. Combine both with a broker interruption for system qualification. |
| Withdraw the release, revoke access, alter bytes or notify an attachment | Require no unauthorized publication. Repeat revocation after Kafka delivery to check independent GOL retirement. `//services/intake:pipeline_integration_test` uses substitute ports (`services/intake/tests/pipeline_integration_tests.rs:24`, lines 349 and 516). Gateway locator checks at `services/gateway/src/application/usecases/gol/host.rs:3229` complement these tests. A live policy change during delivery requires separate evidence. |
| Change the draft, fill the publication page and share a topic between source versions | Only the permitted live revision and source may match. Validate both schema identities even when names coincide. See `services/intake/src/adapters/spi/pipelines.rs:139` and `services/intake/src/application/router.rs:468`. The real Redpanda two-version test is explicitly ignored without dedicated loopback fixtures (`services/intake/src/adapters/spi/kafka/producer_source_release_tests.rs:27`). |
| Crash after a raw send, then after a command before lineage | Compare stable observation IDs across retries, journal state, both consumer groups, command IDs, lineage and durable sink counts. Check deduplication at the actual sink. The ID test at `services/intake/src/application/layers.rs:464` establishes only local stability. Neither a passing smoke test nor a successful notification commit proves exactly-once effects. |
