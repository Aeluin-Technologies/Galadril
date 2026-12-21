# Intake delivery

The [Rust service](src/application/service.rs) remains the reference for
comparison with the [Camel Quarkus candidate](../intake-kotlin/README.md).
Both use [shared Rust Bronze primitives](../../platform/ingestion/bronze/README.md).
Each runtime owns its own Kafka loop and settlement decisions. Use separate
fixtures for comparisons and keep a single publisher on a live stream.

The Goal 1 audits preserve paths at revision `53cba3239`. Their Goal 2
addenda describe the [current source ownership](MIGRATION.md#goal-2-ownership),
[permit and Kafka changes](WIRE.md#goal-2-wire-changes) and
[consumer compatibility](CONSUMERS.md#goal-2-integration). These are source
contracts. They do not establish deployment or runtime equivalence.

## Shared delivery rules

Gateway owns the admission journal. A storage notification only identifies a
candidate. Intake reads authoritative HEAD metadata, validates the tenant and
delegation, and calls the internal permit endpoint before downloading any
bytes. One UUID identifies the read, publish and published phases. Gateway
must return the same published pipeline, revision and source for that attempt.
The read phase returns a stable, opaque Kafka locator. When Vision redeems
it, Gateway revalidates the deployment, object and permissions and opens a
local GOL admission. Permit calls always present the original storage marker.

Intake resolves a fresh deployment, downloads with the quoted storage ETag
as a precondition and verifies the approved SHA-256 before parsing. It
checks the publication reservation before the first record, at each multiple
of 32 and before the next record if a second has elapsed since renewal.
A slow in-flight send does not trigger a background renewal. Each observation carries
the verified whole-object digest, URI, size and media type. A terminal 204
means no further delivery, including secondary attachments. A 409 means
the promotion or another reservation is in progress. Dependency failures
leave the notification offset uncommitted. A crash after a Kafka send may
redeliver stable observation IDs before the journal records completion.
Consumers must enforce idempotency.

Intake consumes parsed rows as it encodes them, retaining only prepared frames
before the first Kafka send. The encoded object is limited to 128 MiB total
and each record to 960 KiB before broker headers. Invalid syntax, sensor
fields, incompatible records or excess output size close the read attempt
through the `rejected` phase. A failed acknowledgment or unavailable schema
registry leaves the offset uncommitted. A broker interruption during delivery
can still leave an already validated prefix requiring replay.

The raw store must provide strong read-after-delete consistency and support
ListObjectsV2. A stale copy notification can be acknowledged without a permit
only when HEAD reports NotFound and a second lookup in the configured bucket
confirms the exact key prefix is empty. Failed or ambiguous lookups are
retryable. A removed raw key must never be reassigned.

## Operator provisioning

Provision three independent random secrets of exactly 32 raw bytes each.
Use read-only workload-specific mounts and restrict direct access to private
Gateway endpoints.

| Path | Workloads | Purpose |
| --- | --- | --- |
| `/run/ingestion-secrets/intake-key` | Gateway and Intake | Permit channel |
| `/run/ingestion-delivery/kafka-key` | Intake and Vision ingress | Raw Kafka source integrity |
| `/run/gol-handoff-secrets/issuer-key` | Gateway and Vision ingress | Exact GOL handoff attestation |

Set `GALADRIL_INGESTION_KEY_FILE` to the permit path and configure
`GALADRIL_INGESTION_GATEWAY_URL` as `http://127.0.0.1:8081` for the shared
network namespace or `http://gateway:8081` in the cluster. Configure
`GOL_HANDOFF_AUTHORITY_KEY_PATH` in Gateway and set `attest_native_inputs`
to true in the ingress configuration. Never mount these secrets in scientific
children or command workers.

Each raw record carries exactly one binary `galadril-ingestion-mac` header.
Its HMAC-SHA256 covers ASCII `galadril.ingestion.v1` followed by the topic,
Kafka key, tenant, pipeline, revision and exact serialized payload, including
the Confluent frame. Each of the six fields is preceded by its unsigned
64-bit big-endian byte length. Text uses UTF-8. Trace headers are independent.
A verified record must still pass current GOL authorization before dispatch.
Scientific source commands require a matching signed input digest before
execution or ledger replay. Raw reads verify the S3 bytes against that identity
before decoding.

Drain source topics before upgrading unsigned producers or rotating the MAC
key. Pause producers, finish outstanding deliveries, update both mounts and
restart both services before resuming uploads. Ingress rejects unsigned or
mismatched raw messages. Re-admit outstanding files from earlier deployments
through Gateway. Retrying an unchanged signed record cannot grant a revoked
permission.

## Migration reference

Rust remains the deployed Bronze service. The [migration baseline](MIGRATION.md),
[wire contracts](WIRE.md) and [cross-service checks](CONSUMERS.md) describe
the behavior to preserve. The [Kotlin candidate](../intake-kotlin/README.md)
consumes live notifications in isolated qualification environments.

Run `bazel test --config=ci --config=ci-test //services/intake:redpanda_test`
on BuildBuddy to exercise both loopback-only broker contracts. The
[fixture](tests/redpanda.sh) starts the pinned E2E Redpanda image and Schema
Registry in an isolated Docker VM. It requires both named Rust tests to run
and pass, then removes the container and its volumes. Keep the ordinary
`:intake_test` and `:pipeline_integration_test` runs alongside this check.
