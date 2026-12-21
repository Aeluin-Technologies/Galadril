# Replacing Rust Intake as the Bronze engine

## Goal 2 ownership

The [shared Bronze library](../../platform/ingestion/bronze/README.md)
extracts operations from the Rust service. The [Rust reference](src/application/service.rs)
and [Kotlin use case](../intake-kotlin/src/main/kotlin/galadril/intake/application/Ingest.kt)
still sequence those operations independently. The proposed allocation in
the dated audit below describes the starting point. The current split is as
follows.

| Goal 1 responsibility | Current implementation |
| --- | --- |
| Domain, connector config, telemetry and source matching | `platform/ingestion/bronze/src/{domain,config.rs,telemetry.rs}` and `application/{pipeline,router}.rs` under that source root. The Rust service re-exports shared modules. |
| Notification and Kafka administration | Both use `adapters/spi/kafka/notification.rs`. Only the oracle calls the admin client. An operator provisions the candidate's topics separately. Each executable supplies its own consumer and broker sends. |
| HEAD, conditional read, Gateway and Registry | Shared `adapters/spi/{storage/s3,permits,pipelines}.rs`. Shared `application/evidence.rs` binds authoritative facts, attempt identity and runtime authorization. |
| Hash, parse, project, prepare and encode | Shared `application/{preparation,parser,layers}.rs` and `adapters/spi/kafka/schema.rs` with `schema/source_writer.rs`. Schema Registry I/O stays in Rust. |
| Runtime supervision | Rust keeps `src/main.rs`, `src/application/service.rs` and `src/adapters/spi/kafka/{consumer,producer}.rs`. The candidate uses [IntakeMain](../intake-kotlin/src/main/kotlin/galadril/intake/composition/IntakeMain.kt), [KafkaLane](../intake-kotlin/src/main/kotlin/galadril/intake/adapter/KafkaLane.kt) and [Acquisition](../intake-kotlin/src/main/kotlin/galadril/intake/application/Acquisition.kt). |

With no arguments, the Quarkus entry point opens a private local
[child process channel](../intake-kotlin/bindings/java/Pipe.java) to
`./intake-bindings`. The fixed preview and GOL probe modes exercise different
paths. The child is part of the same workload and trust boundary. It has no
independent subscription or admission journal. A single worker handles one
pipe exchange at a time with a 330-second service deadline per exchange.
The use case checks a separate 50-minute budget before each inspection,
send and final settlement. A blocking call can outlast the remaining
budget. The Kafka polling interval allows ten minutes of headroom.

The [Rust session](../intake-kotlin/bindings/src/ports.rs) retains evidence,
projected GOL state, prepared bytes and the signing key. The [attempt](../intake-kotlin/bindings/src/ports/attempt.rs)
restricts phase order and rejects output to the notification topic. Each
[reservation](../intake-kotlin/bindings/src/ports/batch.rs) releases at most
32 signatures over successive prepared frames. Kotlin rejects a reservation
request taking 30 seconds or longer, rechecks the one-second window after
the blocking frame transfer and waits for each broker send before completion. Frame
exhaustion in the child alone cannot prove broker acknowledgement.

Camel starts the producer before the consumer, polls one record at a time
with automatic commit disabled and uses a manual commit handle. Kotlin
continues after typed sibling failures. An exception can stop processing
earlier. The processor blocks further settlement until a successful commit
clears its failure flag. An unsettled exchange requests shutdown. Test lost
responses, group reassignment during blocked calls, process termination and
replay with the actual Kafka client before drawing conclusions about parity.

The candidate limits non-null input to 1 byte through 1 MiB. Every eligible
slot, including an invalid path, retains its place. Prepared batches contain
1–50,000 records. Out-of-range inputs require retry. The historical Rust loop
has no corresponding explicit notification count or byte gate. See the
[wire changes](WIRE.md#goal-2-wire-changes) and
[integration constraints](CONSUMERS.md#goal-2-integration) before comparing
outcomes.

## Goal 1 audit (2026-12-21)

This is a source audit of revision `53cba3239`. The current executable is
Rust. The Camel Quarkus allocation below is a design proposal. See
[wire and trust boundaries](WIRE.md) for message formats and
[consumers](CONSUMERS.md) for the other services that must agree at cutover.
Paths starting with `platform/` are repository-relative. Other paths are
relative to `services/intake/`. In source references below, `spi/` abbreviates
`src/adapters/spi/`.

**Preserve the unit of work.** One Kafka notification can identify several
objects. Each object gets an independent Gateway attempt and exactly one
pinned source on an authorized delivery. Each source produces one or more
observations. Only the complete notification advances the input offset.
Gateway owns durable admission, S3 owns the immutable bytes, Registry owns
the active publication, Schema Registry owns writer IDs and Kafka owns the
log and consumer offsets. Intake keeps transient working state. There is
no local delivery database or atomic commit spanning these systems.

## Runtime and ports

| Current boundary | Contract to retain | Proposed implementation |
| --- | --- | --- |
| `src/main.rs:19–96`, `src/config.rs:96–146` | Load trusted settings and initialize dependencies before consumption. Report initialization failures and shut down telemetry on return. | Quarkus composition root, configuration, lifecycle and telemetry. |
| `spi/kafka/consumer.rs:141–314` → `src/domain/ports.rs:187` | One consumer drives `IngestionServicePort.process(FileEvent)`. It owns notification filtering, aggregation and the offset decision. | Camel Kafka route with explicit acknowledgement after aggregation. Keep object outcomes separate from Kafka exceptions. |
| `src/application/mod.rs:25–47,156–315` | `IngestionService` owns the attempt state machine. No adapter decides which phase may follow a read. | One Bronze application service invoked by the route. Use validated objects for evidence, pin, prepared frames and delivery outcome. |
| `src/domain/ports.rs:382–458`, `spi/storage/s3.rs:154–264` | `BlobStorage` distinguishes confirmed retirement from lookup failure and requires conditional download. | S3 client adapter with explicit HEAD, list and conditional GET operations. |
| `src/domain/permits.rs:8–90`, `spi/permits.rs:27–116` | `IngestionPermit.authorize` returns a grant, terminal absence of grant or failure. | Restricted HTTP adapter with phase-aware response handling. Leave journal transitions in Gateway. |
| `src/domain/ports.rs:25–183`, `spi/pipelines.rs:27–130` | `PipelineCatalog` validates tenant scope and provides published or pinned views to `PipelineRouter`. | Generated Registry gRPC client behind a catalogue port. Keep source validation independent of transport. |
| `src/domain/ports.rs:192–277`, `spi/kafka/producer.rs:507–600` | `EventProducer` separates bundled or versioned encoding from delivery of the exact frame. | Schema Registry adapter and pure codecs followed by an acknowledged Kafka send. Prevent automatic reserialization and inherited exchange headers. |

The Rust library groups these layers in one crate. The build links shared
delivery, structured ingestion, Registry and telemetry libraries
(`BUILD.bazel:9–45`). The consumer also imports the Registry lakeFS adapter's
marker predicate directly. A replacement should share the predicate's
contract without taking a dependency on Registry persistence.

### Startup, readiness and shutdown

1. Configure binary telemetry for `galadril-intake`. Load YAML from
   `INTAKE_BOOTSTRAP_PATH` (default `/etc/galadril/connectors.yaml`), then
   parsed `INTAKE` environment overrides with `__` nesting. Join Kafka brokers
   with commas. The default group is `intake-service`. The Kafka schema
   endpoint and Registry gRPC endpoint have different purposes.
2. Build the path-style S3 client for the configured endpoint, region and
   bucket. SDK connect, operation and attempt timeouts are 5, 30 and 10
   seconds respectively. Probe ListObjectsV2 with one key and an outer
   five-second deadline (`spi/storage/s3.rs:47–94`). This does not establish
   consistency or access to every object.
3. Discover files under `/schemas`, configure the producer and register local
   writers before subscription. Initialize the Registry client, router and
   Gateway adapter. Discovery canonicalizes the root, visits canonical paths
   once, skips escapes and follows only in-root paths. A missing root or
   unreadable discovered Avro file fails startup. A non-directory root yields
   an empty list. Unreadable directories and unresolved entries can be
   skipped (`src/application/pipeline.rs:36–126`).
4. Request creation of the configured bucket notification topic with one
   partition, replication factor one and five-second admin operation timeout.
   Accept TopicAlreadyExists. Subscribe with earliest reset and automatic
   commit disabled. This bootstrap policy neither verifies existing topology
   nor provisions every destination (`spi/kafka/mod.rs:16–48`,
   `spi/kafka/consumer.rs:141–172`). Preserve the group and offsets at
   replacement. Decide production topic provisioning separately.
5. The ready log follows subscription. It proves neither successful assignment
   nor a live permit or tenant lookup. The receive loop has no explicit
   signal-driven drain or rebalance callback here. On return, telemetry
   shutdown failure surfaces if processing succeeded. A prior processing error
   takes precedence (`src/main.rs:73–96`).

### Notification handling and concurrency

`spi/kafka/consumer.rs:20–65,181–314` decodes the whole JSON `Records` array
before filtering. Malformed required fields anywhere can fail the envelope.
A Kafka null payload bypasses the handler and reaches commit. Empty bytes
fail JSON parsing. Empty arrays and arrays of skipped records succeed.

- Keep event names beginning with `s3:ObjectCreated`. Percent-decode the
  object key once with fallback to the original on decode error. Avoid form
  decoding of literal plus signs. Skip Registry scope markers
  (`<scope>/_registry/tenant.json` with a valid storage scope,
  `platform/registry/src/adapters/lakefs.rs:44`) and any key with an
  `_lakefs` component. Root and parent path components are record failures.
- Carry bucket, decoded key, verb and event time into `FileEvent`. Time
  defaults to current UTC on each processing attempt. Notification size,
  ETag and content type default to zero or empty and are provisional.
- Await each object in array order. Collect path and service failures while
  still processing later siblings. Return one batch error if any failed.
  A sibling can already have completed durable effects. Never let a split
  exchange commit independently or convert a failed batch to success.
- One loop awaits a whole message and its synchronous commit before receiving
  the next. Ordering is partition-local. One slow object can delay all
  assignments on this consumer. No explicit per-tenant work pool, message
  cardinality limit, overall attempt deadline or poll interval adjustment
  appears in the loop. Parallelism across replicas depends on partitions.
- Extract the remote W3C context, create `kafka.message.process` and nested
  `intake.process_object` spans, capture lineage from the active context and
  propagate W3C headers on send. Parent attachment failure warns and continues.
  `messaging.process.count` and `messaging.process.duration` in seconds use
  success/error status for non-null handler results **before commit**.
  Terminal skips and acknowledged rejections can count as success
  (`spi/kafka/consumer.rs:79–133,202–244`, `src/telemetry.rs:29–103`).
  Track commit failures separately. Keep payloads and private evidence out
  of logs, including aggregated exceptions.

## Object attempt

### 1. Bind immutable storage facts

`spi/storage/s3.rs:98–264`, `src/domain/object_key.rs:8–56`,
`src/domain/ports.rs:322–427` and `src/application/mod.rs:170–228` govern
the transition from a candidate to a permit request.

- Require the configured bucket. Validate key segments before HEAD and GET.
  The tenant allows ASCII letters, digits, underscore and hyphen up to 64
  bytes. Later components additionally allow interior dots. Reject traversal,
  NUL, reserved names and failures of secondary filename sanitization.
  Validation trims components and skips empty later segments. The nominal
  256-byte component limit is further constrained by the sanitizer
  (`src/domain/object_key.rs:63–84`). Keep the original decoded key for
  storage and evidence. Do not normalize distinct keys into one.
- Only a service HEAD NotFound followed by ListObjectsV2 for the exact key
  prefix can yield `RetiredObject`. Require the same bucket and prefix,
  explicit non-truncation, zero key count and empty contents. Even a longer
  key sharing the prefix prevents confirmation. Strong read-after-delete
  consistency and permanent key retirement are operator assumptions
  (`README.md:29–33`).
- Normalize HEAD metadata keys to trimmed lowercase and trim values. Split
  viewer entries on commas, trim and discard empty entries. Use Gateway
  metadata exclusively. Verify owner, issuer, delegation, Gateway origin,
  ingest permission, exact raw resource and matching tenant prefix. The GOL
  handle must be nonempty, at most 4096 bytes and free of whitespace and
  control characters. These checks precede the authoritative Gateway call.
- Require 1 byte through 32 MiB, a 64-character lowercase hexadecimal SHA-256
  and a nonempty ETag after stripping outer quotes. Its core is at most 256
  graphic ASCII bytes excluding quotes, comma and asterisk. A nonempty
  reported core must agree. Keep the HEAD validator including its quoting.
  Replace size and media with HEAD facts. Strip media parameters, trim,
  lowercase ASCII and reject an empty result.

### 2. Obtain a pin and resolve one source

Create a UUIDv4 per object attempt. Keep the original storage marker and
evidence for **every** phase. On a successful `read`, substitute the returned
locator only in a copy used for runtime authorization and validate it again.
A later grant or receipt must match pipeline, revision and source. Locator
equality is outside `same_route` (`src/domain/permits.rs:55–81`,
`src/application/mod.rs:229–308`).

The delivery path calls `admitted` with the pin **before GET**. It bypasses
the five-second, 10,000-entry tenant cache used by the unpinned lookup.
The latter can return multiple pipelines sorted by pipeline and revision,
cache invalid regex state and invalidate a tenant. It is not a fallback for
delivery (`src/main.rs:62–65`, `src/application/router.rs:80–283`).

1. Validate tenant syntax and key prefix. Pipeline and revision use the
   tenant alphabet with a 128-byte maximum. Within a ten-second routing
   timeout, Registry must confirm the requested tenant as the first existing
   result, then list published pipelines with limit 100. Decode the page as
   live, UTF-8 runtime views. Use the requested tenant and runtime
   `head_revision_id`. Exactly one entry for the logical pipeline must have
   the required revision and no competing entry may exist. A page of 100
   works only for a pin. Complete discovery rejects a full page because
   truncation is unknown. There is no pagination fallback.
2. Limit the selected definition to 5 MiB. Parse through config-rs YAML into
   `PipelineConfig.sources` (`src/application/pipeline.rs:17–28`,
   `src/domain/models.rs:27–76`). Defaults are `metadata` and `object_store`.
   Filter by exact source ID before rule compilation. Schema identity and
   document must appear together and recompilation must reproduce the
   identity (`src/domain/ports.rs:206–219`).
3. Match the Rust regex against the full decoded key using search semantics
   with 10 MiB compiled and DFA size settings. A group filter requires the
   exact group in `<tenant>/raw/<group>/…` and uses the tenant alphabet and
   bound. Allow up to 16 media filters, each a token pair of at most 128
   bytes. Compare case-insensitively without parameters. An empty list
   accepts any media. Invalid media with an applicable restricted rule
   fails resolution. Collapse identical resolved routes and fail on conflicting
   matches or no admitted match (`src/application/router.rs:184–244,288–377`).
   A JVM regex engine needs compatibility and resource-limit tests before use.

### 3. Verify and prepare the entire object

GET with `If-Match` on the HEAD validator, even for reference parsers.
Require Content-Length in 0 through 32 MiB, reject chunk overrun or short
read, then require exact HEAD length. Hash the entire body before parsing.
`requires_content` describes parser needs only. It never authorizes skipping
integrity verification (`spi/storage/s3.rs:154–187`,
`src/application/mod.rs:320–359`, `src/application/parser.rs:17–62`).

| Parser | Projection and constraints in `src/application/parser.rs:31–193` |
| --- | --- |
| `csv`, `tsv` | Header-based comma or tab rows. Preserve `id` as a string. Try f64, then Rust boolean, then original string for other cells. |
| `json` | One object or an array of objects. |
| `ndjson`, `jsonl` | Split on LF, skip ASCII-blank lines and require one object per remaining line. |
| `sensor_json` | JSON plus nonblank string `measurement_type` and presence of `value` or `dimensions`. Presence alone does not validate the value type. |
| `text` | One complete UTF-8 string in `content`, with `encoding` set to `utf-8`. |
| `image`, `audio`, `video` | One reference containing storage URI, full key as original filename and MIME type. Accept octet-stream or a media string beginning with the parser name. |
| `document` | Same reference, rejecting image/, audio/ and video/ prefixes. |
| `binary`, `metadata`, `passthrough` | Same reference without a family check. No embedded binary bytes. |

Unknown parsers and zero records fail preparation as invalid records.
Structured parsers first invoke the existing shared validator using the
parser's syntax MIME, independently of the HEAD media filter
(`platform/ingestion/structured/lib.rs:11–124,150–284`). Preserve its scan
before ordinary maps can discard duplicate fields.

- Budget 1 byte through 32 MiB of input, 50,000 rows and
  200,000 values. Tables count rows times width. JSON counts scanner visits
  including containers, with root depth zero and maximum depth 64. Row IDs
  are read separately. NDJSON shares one budget across lines.
- Enforce table framing, 1–512 columns, unique trimmed control-free headers
  of 1–128 bytes, 65,536-byte cell limit, finite numeric values and rejection
  of nonnumeric formula prefixes. Explicit IDs must be unique and nonblank.
  JSON rejects duplicate keys even in nested objects and checks explicit
  string IDs against generated decimal ordinals as well.

Hashing and parsing run via `spawn_blocking`. Parsing materializes a vector
of rows. Encoding consumes rows in order and yields every 32, keeping
prepared key/frame pairs. Require each frame to contain 1 byte through 960 KiB
and the sum to stay within 128 MiB
before headers (`src/application/mod.rs:337–411`). These are encoded byte
limits. They do not bound total heap, transient allocations, keys or the
Kafka request size. A replacement must retain bounded worker admission
until work exits, even after cancellation. Do not stream early rows to Kafka
while later ones can still fail validation.

### 4. Preserve observation identity and provenance

`src/application/layers.rs:11–186,330–350` defines UUIDv5 in the URL namespace
over UTF-8 bytes of `kind:value`, serialized as a hyphenated UUID. Let
`V` be `s3://<bucket>/<key>#<ETag core>`. Let `F` be the original string
ID or the decimal zero-based record ordinal.

| Field | UUID input |
| --- | --- |
| Ingestion | `ingestion:<V>` |
| Source object and lineage correlation | `source-object:<V>` |
| Source event | `source-event:<event verb>:<V>` |
| Observation, lineage idempotency key and Kafka key | `observation:<source object UUID>:<F>` |

Preserve supplied row IDs or fill absent ones with the observation UUID.
The fragment remains `row:<ordinal>`. IDs exclude attempt, trace, pipeline
and revision. A replay can change timestamps or trace context without
changing the observation key. Downstream effects need their own tenant and
revision scope.

- Overwrite `ingested_at`, `storage_path`, `source`, `observation` and
  `authz`. Fill a missing top-level timestamp only. Nested event time uses
  a numeric timestamp or receipt time in milliseconds and records the
  fallback. Preserve integer precision where possible, then truncate toward
  zero and saturate to i64. Floating projections require finite values.
- Preserve observation schema version `3.0.0`, source class and IDs, record
  sensor/device overrides, capture and sequence, whole-object SHA-256,
  normalized media, size and URI even for fragments. Concurrent group falls
  back from explicit group to capture to source object. Include trace,
  supersession and empty parent list as defined in the lineage projection.
- Preserve quality, covariance and spatial data. Explicit coordinates precede
  a bounding-box midpoint. Input classification uses media then extension,
  including point clouds, with binary fallback
  (`src/application/layers.rs:189–310`).
- Build parent, reader and owner tuples from trusted hints. Bare subjects
  default to users. Only users can own. Role and group readers require
  tenant-local membership. Set `service:intake` as principal and execution
  identity, request `materialize` on the original raw resource and retain
  actor, issuer, delegation and runtime locator
  (`src/application/mod.rs:49–152`). These are pre-encoding projections.
  Verify the fields actually retained by each writer.

### 5. Encode, reserve and deliver

Writer selection is ordered (`src/application/mod.rs:377–397`).

1. A published source writer takes precedence. Cache up to 32 writers by
   schema digest. On miss, register the self-contained document under
   `galadril-source-<sha256>` and read it back by ID within a combined five
   seconds. Reject references or changed identity. Resolve the datum against
   that schema and frame it with the returned ID
   (`spi/kafka/source_writer.rs:21–110`).
2. Otherwise a schema path selects Avro by record name. Startup compiles
   dependencies, requires record roots, inlines dependencies for registration
   and indexes full names and path suffixes, rejecting conflicting aliases.
   An unknown alias is used literally as a subject. This path does not pin a
   writer by source digest (`spi/kafka/producer.rs:137–244,317–384,507–534`).
3. Without either selector the producer serializes JSON bytes. This branch
   exists in code. Verify downstream support before enabling a schema-less
   publication. Schema registration can already have occurred before a
   record rejection, even though no observation was sent.

After successful preparation, call `publish` before ordinal zero, each
multiple of 32 and whenever at least one second has elapsed since the last
successful check at a record boundary. This is not a background timer during
a slow send. Stop on revocation. Sign and await each frame individually on
the selected topic. Producer settings are all acknowledgements, five-second
message timeout, four-second socket and metadata request timeouts and a
five-second send queue wait. Only after every send succeeds, call
`published` once (`src/application/mod.rs:265–315`,
`spi/kafka/producer.rs:100–106,546–600`). Acknowledgement order does not
imply consumer order across different Kafka partitions.

## Failure and recovery matrix

“Complete” means that object permits the batch to advance if every sibling
also completes. “Replay” means the handler fails, the loop exits without a
successful offset acknowledgement and recovery depends on supervision and
the group's durable offset.

| Boundary and durable state | Current outcome | Evidence or missing test |
| --- | --- | --- |
| Receive failure before handling | Sleep one second and continue. No handler or commit for that receive. | `spi/kafka/consumer.rs:188–201`. Inject disconnects during cutover qualification. |
| Invalid envelope, unsafe path or failed sibling | Replay. Earlier or later siblings can have Gateway receipts and broker effects. No local dead-letter diversion. | `spi/kafka/consumer.rs:381,626,657` covers mock replay, traversal and batch isolation. |
| Confirmed retirement | Complete without a permit. Ambiguous absence, missing bucket or changed HEAD evidence requires replay. | `spi/storage/s3.rs:342,412`, `src/domain/ports.rs:465,522`. |
| Gateway journal busy | Only HTTP 409 retries in place with the same attempt. Delays in ms are 100, 250, 500, 1000, 2000, 4000, 8000, 16000, then 32000 three times. Exhaustion, transport uncertainty, invalid grants and other unexpected statuses require replay. | `spi/permits.rs:53–116,126`. Test lease expiry and long blocked polls. |
| Gateway terminal 204 | Complete. A read denial avoids GET. Publish revocation stops remaining sends without undoing an acknowledged prefix. A 204 also satisfies rejected or published completion. | `src/application/mod.rs:229–315`, `tests/pipeline_integration_tests.rs:516`. Test revocation after a prefix. |
| Missing, stale or ambiguous pin, GET failure, digest mismatch or authorization injection failure | Replay. No automatic rejection receipt for these failures. A read reservation may remain. | `spi/pipelines.rs:139–223`, `src/application/router.rs:468,588,628,666`, `tests/pipeline_integration_tests.rs:516`. |
| Invalid syntax, no rows, enrichment error, incompatible datum or frame budget violation | `InvalidRecord` during preparation triggers `rejected` before any send. Complete only on 204 or a matching receipt. Failed rejection requires replay. | `src/application/mod.rs:248–264`, `spi/kafka/producer.rs:479–503`, `spi/kafka/source_writer.rs:114`, `tests/pipeline_integration_tests.rs:516`. |
| Schema infrastructure or definition failure | Startup fails or object requires replay. Bundled converter classification depends on specific non-retriable error strings. Preserve the error categories in typed outcomes. | `spi/kafka/producer.rs:1056,1226,1263`. |
| Send failure, process death, failed completion or mismatched receipt | Replay can duplicate a prefix or the entire object. A Gateway journal update may have succeeded even if its response was lost. Obtain fresh admission on replay. | `src/application/mod.rs:287–309`. Test crashes between every durable effect. |
| Synchronous commit failure after handling | Stop. Check the broker's committed position on restart. Never advance via a later successful offset in that loop. | `spi/kafka/consumer.rs:234–247,381`. Test ambiguous commits and partition revocation against a broker. |

## Evidence required before replacement

The current Bazel targets are `//services/intake:intake_test` and
`//services/intake:pipeline_integration_test` (`BUILD.bazel:46–64`).
This inventory describes source coverage, without asserting a passing run.

- Keep the mocked lifecycle, non-trigger plugin and failure matrix in
  `tests/pipeline_integration_tests.rs:84,349,516`. Preserve parser, layer,
  delegation, tenant isolation, schema discovery and writer cases in
  `src/application/parser.rs:204`, `src/application/layers.rs:359`,
  `src/application/mod.rs:440`, `src/application/router.rs:417`,
  `src/application/pipeline.rs:204` and `spi/kafka/producer.rs:617`.
  Include shared validator cases from `platform/ingestion/structured/lib.rs:292`.
- The Redpanda and Schema Registry fixture tests in
  `spi/kafka/consumer_mail_tests.rs:138` and
  `spi/kafka/producer_source_release_tests.rs:29` are ignored in the ordinary
  unit run. The dedicated `//services/intake:redpanda_test` now requires both
  to pass against an isolated broker. Single-node success leaves real broker
  failover unqualified.
- Share versioned test vectors for keys, marker exclusions, media matching,
  regex behavior, structured limits, coercions, UUID inputs, observation
  projection, schema identity and exact signed bytes. Keep pure validation
  and encoding in reusable libraries where consumers share the contract.
  Keep broker lifecycle, HTTP retries, storage clients and tracing in
  adapters. Keep admission sequencing and error classification in Bronze.
  Leave downstream GOL re-admission, command routing, compute and effect
  idempotency with their current owners.
- Exercise 31/32/33 records, delayed sends, aggregate overflow on the last
  row, duplicate notifications, lost responses, rebalance during a batch,
  cancellation during CPU work, shutdown and restart. Measure peak memory,
  poll liveness and tenant starvation under worst-case valid inputs.
  Verify no stale worker sends or commits after losing ownership.
- Compare implementations using isolated fixtures and captured expected
  outputs. Avoid running two live publishers against the same journal.
  Drain the Rust consumer, reconcile pending attempts and committed offsets,
  then start the single replacement under the intended group. Rollback
  requires the same ownership transfer and replay checks. Preserve the
  separate drain procedure for key changes in [operator guidance](README.md).
