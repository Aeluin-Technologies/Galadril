# Intake on Camel Quarkus

Intake consumes storage notifications and publishes authenticated Bronze
observations through Camel Quarkus. The JVM image is the default. Native is
available on Linux amd64 for workloads within the verified reader set.

**Architecture complete. Production rollout on hold.** Camel is the only
Bronze consumer. The [qualification record](../../build/quality/CONFORMANCE.md#bronze-cutover-review)
separates the evidence for this change from the live admission and delivery
checks still needed for each installation. Follow the [release criteria
and ownership transfer](MIGRATION.md) before upgrading.

## Runtime and ownership

For external sources, run a separate [governed acquisition worker](ACQUISITION.md)
with `--acquire`. It reconciles leased source revisions and submits bounded
observations to Gateway. The ordinary command runs the Bronze consumer
described below. The two roles have distinct credentials and lifecycles.

| Bazel library | Responsibility |
| --- | --- |
| [Domain](src/main/kotlin/galadril/intake/domain) | Validated tenant, pipeline, revision, source, observation key and delivery |
| [Application](src/main/kotlin/galadril/intake/application) | Acquire every sibling, reconcile permits and exact routes, enforce windows, settle or replay |
| [Adapter](src/main/kotlin/galadril/intake/adapter) | Map the private binding, transfer W3C carriers, consume with Camel Kafka and publish a fresh binary exchange per frame |
| [Composition](src/main/kotlin/galadril/intake/composition) | Start Quarkus, own the Camel runtime, supervise one polling lane and shut down on uncertainty |
| [Process binding](bindings/README.md) | Retain object evidence, live GOL coordinates, prepared frames and signing keys. Use the [shared Rust implementation](../../platform/ingestion/bronze/README.md) for all content and schema operations |

The [Bronze acquisition port](src/main/kotlin/galadril/intake/application/Acquisition.kt)
defines an exclusive session, including inspection, admission, resolution,
whole-batch preparation and release. A new Bronze storage adapter must implement these
operations and supply an equivalent authority and settlement contract.
It cannot inject an exchange, endpoint URI, processor, credential or
arbitrary bytes into the signing path. The current storage adapter is S3.
There is no public Camel listener or plugin route loader.

The consumer uses the synchronous [Camel Kafka component](https://camel.apache.org/components/4.18.x/kafka-component.html)
directly on the polling thread. A processor retains the commit handle.
Each outgoing exchange starts empty and has one typed producer. This avoids
copying inbound authority headers and keeps a broker acknowledgement paired
with the exact reserved frame. Generic S3 polling and schema inference
would bypass the journal's object version and pinned writer respectively.
Use the private Rust client for the conditional GET and Schema Registry
operations. Camel never reserializes the value.

## Admission and recovery

1. A notification is a hint. Decode its complete envelope, retain candidate
   order and ignore out-of-scope markers. Inspect the
   configured bucket. A late missing object requires independent confirmation.
2. Bind HEAD facts and a fresh attempt ID. Request a read permit from Gateway.
   Require the [v2 GOL projection](WIRE.md#gateway-v2)
   and the matching immutable Registry deployment. A changed tenant,
   source, revision, generation or grant fails closed. Gateway and Loth
   own live policy, semantic and IFC decisions. The binding uses canonical
   Rust identities. Neither the child nor Camel is a security boundary.
3. Fetch the exact object conditionally and verify the whole digest. Prepare
   and encode every row before sending the first. Text and structured inputs
   use the shared bounded parsers. Document and media references preserve
   their storage identity. Attach-only evidence cannot initiate a new run.
   Preserve provenance, object identity, ordinal, original delegation and
   the runtime locator expected by Vision. A deterministic invalid batch
   goes through Gateway's rejected phase.
4. Reserve before the first observation, every 32 records and after one
   second. Reject a reservation round trip of 30 seconds or longer. Check
   the window again after transferring each signed frame. An expired
   transfer abandons the attempt before sending. Wait for all broker
   acknowledgments before the published phase.
5. A terminal refusal ends the object without further sends. A dependency
   failure, ambiguous receipt or offset error fences the lane. Continue
   other siblings after a typed error within the processing budget. Commit
   one offset synchronously only when all siblings have terminal outcomes.
   On interruption restart with new checks and stable observation keys.
   A broker send and Gateway's journal cannot commit atomically. A prefix
   can repeat. Vision must authenticate and reauthorize before effects.

The broker receives [binary CloudEvents](../../platform/vision/rust/CLOUDEVENTS.md).
The exact Confluent Avro frame stays in the value. The delivery MAC covers
topic, key, tenant, pipeline, revision and value. The envelope's event ID
must match the signed key. Event type, source, content type and W3C fields
confer no authority. Every route requires a nonblank Avro schema path,
including routes using an immutable document. Keep writer identities, field
aliases and versions immutable. JSON input is parsed before Avro encoding.

## Operating limits

- Use the provisioned [connector sets](bindings/src/ports/destinations.rs).
  Mount `/schemas`, the read-only connector file and the two separate
  [workload keys](#operator-provisioning). Keep `/`
  immutable. The image runs as UID and GID 65532. No consumer configuration
  comes from object content or message headers.
- The [S3 relay](../../infrastructure/docker/s3-notifications.yaml) uses
  [Franz compression negotiation](https://warpstreamlabs.github.io/bento/docs/components/outputs/kafka_franz/#compression).
  Keep [Snappy enabled during native compilation](https://quarkus.io/guides/kafka/).
  Quarkus extracts the pinned Kafka codec under a fixed filename in
  `java.io.tmpdir`. Mount a **private** `/run/intake-runtime` tmpfs for each
  process with mode 0700, UID and GID 65532, executable mappings, `nosuid`
  and `nodev`. The [image check](runtime/image.sh) limits it to 4 MiB
  and keeps general `/tmp` non-executable. Never share the extraction
  directory between replicas or trust a library provided by a plugin.
- Precreate the notification and output topics. Grant the group's consumer
  read access only to `s3-notification`, producer write access only to the
  approved publication topics and the required metadata and idempotent
  write permissions. Deny topic administration and access to control
  streams. Enforce egress at the workload boundary. The private Docker
  test broker uses plaintext and does not qualify a production ACL or TLS
  installation. Deny plugins access to the child, filesystem and broker.
- Non-null notifications are bounded to 1 MiB. Object admission is limited
  to 32 MiB. Retain at most 50,000 records, 960 KiB per encoded frame and
  128 MiB of encoded bytes per batch. These are payload limits, separate
  from JVM, parser, broker and exporter memory. Use container quotas.
- One notification per poll, one channel call at a time. Check a 50-minute
  attempt budget before each inspection, send and final settlement against
  a 60-minute maximum poll interval. A blocking call can cross a deadline.
  Long broker stalls or a rebalance can still cause replay. A permanently
  malformed notification requires operator repair without skipping a
  pending offset. The adapter closes each notification span even if the
  group becomes idle.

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

## Tracing and measurements

The [managed OpenTelemetry2 tracer](telemetry/CamelTrace.java) starts one
internal span from the validated Kafka carrier. The private Rust session
retains the original broker and object instrumentation. Vision receives
the current object context with the signed frame. The route span ends
after the commit decision. The route histogram stops before the separate
commit measurement. The broker series includes the wait for commit.

The [child launcher](bindings/java/Pipe.java) replaces any inherited
`RUST_LOG` with a fixed target filter. It keeps binding spans and warnings
from the shared Bronze library. Transport events can include complete
object paths. Dropping URL attributes at the Collector would still let
those events through. Verify the stored trace with an object-path canary
and check that the vendor field travels only on the W3C carrier.

[Micrometer](telemetry/IntakeMeters.java) records only closed operation
and outcome sets, elapsed seconds and managed heap bytes. Quarkus exports
through its OpenTelemetry SDK. Disable generic endpoint tracing, message
history, automatic binders and HTTP listeners. Preserve the deployment's
OTLP gRPC address in `OTEL_EXPORTER_OTLP_ENDPOINT`. Use the approved
Collector address for both processes, with egress restricted by the
workload environment. The two processes share the container hostname
and deployment stage. Keep the environment and service version stable
through rollout. SDK language distinguishes Java, including Native Image,
from Rust. See [Intake diagnostics](../../docs/src/operations/intake_dashboard.md)
for signal meaning, limits and recovery checks.

## Executable evidence

Run the [mandatory gates](../../build/quality/kotlin/README.md) and
[isolated comparisons](../../tests/e2e/README.md#camel-bronze-qualification) on
Linux x86-64 BuildBuddy. The runtime package builds `:fast_jar` (verified JVM layout),
`:intake_native` (GraalVM) and `:linux_jvm` and `:linux` (OCI). No arguments
starts the service. Unknown arguments fail closed. `--verify-gol` repeatedly
checks accepted and foreign projections with a credential-free child.
`--preview` retains the synthetic Direct request for 33 rows, verifies two
batches and exits. Neither command connects to the ingestion authorities.
The [compiler probe](interop/README.md) additionally checks syntax and
semantics against canonical Rust GOL.
