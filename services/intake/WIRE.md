# Intake delivery compatibility reference

## Goal 2 wire changes

Use the [current ownership map](MIGRATION.md#goal-2-ownership) for moved
paths. The historical byte derivations below remain the baseline.

**Gateway.** The Rust reference calls the legacy permit operation. The
[shared client](../../platform/ingestion/bronze/src/adapters/spi/permits.rs)
also exposes `authorize_bound`. The Kotlin candidate's Rust binding requests
`x-galadril-ingestion-contract: 2` on the same endpoint, with the original
request body. A 200 must supply both `permit` and `binding`. The latter
contains `tenant`, `ontology_id`, `symbol_key`, `generation`,
`source_revision`, `block_id` and `fingerprint`. The
[Rust projection decoder](../intake-kotlin/bindings/src/gol.rs) validates
the tenant and qualified symbol, parses canonical identities and compares
subsequent projections to the read projection. A missing, foreign, malformed
or changed projection leaves the offset unsettled. There is no downgrade
to a bare grant. A 204 still ends the attempt without a grant. Projection
equality cannot replace Gateway's live authorization.

**Kafka.** The candidate builds a fresh exchange for each signed frame.
[CloudPublisher](../intake-kotlin/src/main/kotlin/galadril/intake/adapter/KafkaLane.kt)
sets `ce_specversion` to `1.0`, `ce_id` to the observation key,
`ce_source` to `urn:galadril:intake` and `ce_type` to
`io.galadril.ingestion.observation.v1`. The value stays binary and unchanged.
`content-type` is `application/avro` for the Confluent frame or
`application/json` for the schema-less object path. Only the Avro path
matches [Vision's binary profile](../../platform/vision/rust/CLOUDEVENTS.md).

Delivery v1 still authenticates topic, key, tenant, pipeline, revision and
complete value. The CloudEvents headers are outside the MAC. Vision checks
`ce_id` against the authenticated key and requires the complete fixed profile
when any profile field appears. Removing all five leaves a possible legacy
representation. Neither representation identifies a trusted producer by
its headers alone.

The Kotlin [publication](../intake-kotlin/src/main/kotlin/galadril/intake/domain/Publication.kt)
and [delivery](../intake-kotlin/src/main/kotlin/galadril/intake/domain/Delivery.kt)
types additionally check source syntax and UTF-8 length, destination topic
syntax, lowercase UUIDv5 key, 32-byte MAC length and bounded frame shape.
These structural checks do not decode Avro or verify a signature. The Rust
session signs only retained prepared bytes. Vision verifies the received bytes.

## Goal 1 audit (2026-12-21)

This source audit covers Rust revision `53cba3239`. Paths beginning with
`src/` and `tests/` are relative to `services/intake/`. Other paths start
at the repository root. The test inventory records available evidence only.
It does not establish a successful deployment or a Camel implementation.

## Proposed Camel boundary

Keep one trusted implementation of the permit state machine, object verification,
route selection, observation and authorization projection, writer resolution,
framing and delivery MAC. Reuse the Rust owners below behind a narrow adapter.
Gateway remains the only admission journal and locator issuer. Vision remains
responsible for verifying the actual broker record and authorizing dispatch.

Camel can schedule notification consumption, apply backpressure and carry
opaque records to a transport adapter. If Camel sends to Kafka, pass the
exact topic, byte key, byte value and ordered header entries, preserve binary
values and duplicates, await broker acknowledgement and return failures to
the attempt owner. A map that coalesces repeated names loses evidence needed
for rejection. Disable automatic conversion, subject selection, arbitrary
inbound header propagation, payload logging and independent retries of
prepared sends. Re-enter admission on redelivery. A route completion callback
must distinguish terminal refusal from dependency failure before committing
a notification. Keep credentials, raw markers and locator generation out of
route definitions, tracing, error queues and exchange diagnostics.

## Authority before encoding

1. A notification selects a candidate in the configured bucket. HEAD supplies
   the actual version, size, media type and Gateway-replaced metadata. Ignore
   object tags and caller-supplied grants. Require a matching reported ETag
   when present after trimming surrounding quotes, a nonempty validator,
   an object size from one byte through 32 MiB, and 64 lowercase hexadecimal
   digest characters. Require the path tenant, owner, `service:gateway`,
   `ingest`, exact `raw:<key>`, issuer, delegation and a nonempty admission
   marker of at most 4096 bytes without whitespace or controls.
   See `src/adapters/spi/storage/s3.rs:125-263` and `src/domain/ports.rs:322-425`.
2. Intake posts JSON to `/internal/ingestion/permit` at the configured HTTP
   origin `127.0.0.1:8081` or `gateway:8081`. Its single Bearer value is
   lowercase hex of the 32 raw permit bytes. Gateway accepts a single
   64-digit hex credential and checks a domain-separated proof locally.
   The wire carries a reusable credential. Isolate this channel. The client
   disables proxies, redirects and automatic retries, with 3 s connect and
   15 s request limits. See `src/adapters/spi/permits.rs:27-115` and
   `services/gateway/src/adapters/inbound/graphql/permit.rs:17-84`.
3. Send `tenant`, `object_key`, `etag` including storage quoting, numeric
   `size`, lowercase parameter-free `media_type`, `owner`, `issuer`,
   `viewers` array, `delegation_id`, original `gol_admission`, `sha256`,
   fresh UUIDv4 string `attempt_id` and `phase`. Change only the phase
   within an attempt. A 200 response of at most 8192 bytes must decode to
   `pipeline_id`, `revision_id`, `source_id` and optional `gol_admission`
   strings without unknown fields. Only `read` supplies the required live
   locator. Compare all three route coordinates on subsequent grants.
   See `src/domain/permits.rs:8-79` and `src/application/mod.rs:191-258`.
4. Gateway checks the tenant/object journal row, promotion state, exact
   evidence, UUID, lease, actor, context and route. Attachments and nonempty
   viewer lists are refused. Background work clears interactive MFA and uses
   the current UTC hour. Tenant Ingest can fall back on explicit denial to
   group Ingest for `<tenant>/<group>`. Dispatch also requires raw View,
   approved ingress floor, matching ontology generation and source revision,
   and checked GOL Transfer to `kafka` for `pipeline_dispatch`. Provisioning
   the source instance does not settle relationship, conditional, Cedar or
   flow checks. See `services/gateway/src/application/usecases/uploads.rs:231-264,842-987`
   and `services/gateway/src/application/usecases/gol/host.rs:354-474`.
5. Require a live Registry tenant and pinned published route. Catalog lookup
   cannot confer user permission. Download only after read admission with
   `If-Match` on the storage ETag. Compare length and whole-object SHA-256
   before parsing. See `src/adapters/spi/pipelines.rs:28-93`,
   `src/application/router.rs:125-246,286-344`,
   `src/adapters/spi/storage/s3.rs:154-188` and `src/application/mod.rs:327-350`.

### Lease, refusal and revocation semantics

| Phase or result | Required behavior |
| --- | --- |
| `read` | Reserve the reader for 120 s. Store the locator hash in Gateway. Put the returned locator only in runtime authorization. Keep using the storage marker for permit calls. |
| `rejected` | Close an invalid batch under the live reader and audit the rejection. Send no prefix. A failed close leaves the notification unsettled. |
| `publish` | Acquire or renew a 60 s publishing lease before record zero, each multiple of 32 and when at least one second has elapsed at a pre-send check. A blocked send has no independent heartbeat. Stop on revocation. |
| `published` | Only the current live publisher can finish after all sends succeed. An interruption between sends and completion permits replay. |
| 204 | Terminal non-delivery or stop. On completion or rejection Intake also accepts 204 without a route receipt. This cannot retract earlier sends. |
| 409 | Retry the same request after 100, 250, 500, 1000, 2000, 4000, 8000, 16000, 32000, 32000 and 32000 ms. Exhaustion fails the attempt. |
| Other HTTP status, incomplete response, timeout, lost acknowledgement, changed pin or dependency failure | Propagate failure without committing the notification. Avoid ambiguous inline resubmission. |

See `services/gateway/src/domain/upload.rs:252-329`,
`services/gateway/src/application/usecases/uploads.rs:906-987`,
`src/adapters/spi/permits.rs:69-115` and `src/application/mod.rs:243-314`.
Gateway explicitly maps typed identity or destination unavailability in the
permit checks to refusal. Other errors propagate to the HTTP adapter as 503.

An unexpired Promoting session returns 409. With an expired promotion lease
and an exact match on the promoted ETag, Gateway first attempts to recover
upload completion. Expired Promoting sessions, Published and Rejected return
204 on replay. A lost completion reply after the Published save therefore
does not authorize a second send. Distinguish this case from losing the
process before that save. See
`services/gateway/src/application/usecases/uploads.rs:865-904`.

## Record identity and authority projection

Let `U(s)` be the standard hyphenated UUIDv5 string for the URL namespace
and UTF-8 bytes of `s`. Concatenation here uses literal delimiters and the
original key. See `src/application/layers.rs:23-110,136-186,312-349`.

```text
version          = "s3://" + bucket + "/" + key + "#" + unquoted_etag
ingestion_id     = U("ingestion:" + version)
source_object_id = U("source-object:" + version)
source_event_id  = U("source-event:" + event_name + ":" + version)
fragment         = supplied_nonempty_string_id or decimal_zero_based_ordinal
observation_id   = U("observation:" + source_object_id + ":" + fragment)
Kafka key        = UTF8(observation_id)
```

The event ID helper also trims validator whitespace and substitutes
`unavailable` for an empty validator. Validated HEAD versions exclude that
case. Preserve supplied string IDs and fill absent IDs with the observation
ID. Reject empty, null and non-string IDs. The lineage idempotency key is the
observation ID, correlation ID is the source object ID and fragment ID is
`row:<ordinal>`. The helper alone cannot prevent collisions. Structured
parsing rejects blank or duplicate IDs and conflicts with a fallback
ordinal in JSON and NDJSON before delivery. Preserve these checks in
`platform/ingestion/structured/lib.rs:104-119,230-239`.
The formula omits publication coordinates.
Scope downstream deduplication to the intended tenant, publication and effect.
Do not collapse different routes or suppress reauthorization on a replay.
Timestamps and trace data can change across attempts even for a stable key.

Overwrite source, storage path, ingestion time, observation and `authz`.
The observation carries the exact object URI, media type, full size and
whole-object digest labeled `SHA256`, even for individual fragments.
Authorization carries tenant, tenant-parent and user-owner tuples on the
raw resource, `service:intake` as source principal and execution identity,
initiating owner, provenance, delegation, renewed locator, requested
`materialize` permission and raw resource. The tuple builder also understands
user readers and tenant-local group/role members. Gateway currently refuses
viewer evidence on this permit path. These fields describe the pre-encoding
object. The actual writer can project fewer fields, as illustrated by
`tests/fixtures/signalprobe_reading.avsc:1-34`. See `src/application/mod.rs:49-152,360-410`.

## Writer and exact bytes

**Published source.** Require both `source_schema` and
`source_schema_document` or neither. Compile the self-contained record and
match fullname and SHA-256. Hash compact JSON with recursively sorted object
keys. Preserve array order, defaults, logical types and other attributes.
The document limit is 1 MiB. The compiled structure has a separate digest.
See `src/application/router.rs:293-302`, `src/domain/ports.rs:206-220` and
`platform/registry/src/domain/source_schema.rs:14,57-117`.

Cache up to 32 writers by published digest. On a miss register the exact
document without references under `galadril-source-<sha256>`, then fetch
the Avro schema by returned ID within the same five-second budget. Reject
references, compilation failure and identity mismatch. Resolve the datum
against that writer and frame it with its ID. Never substitute the newest
same-name schema. See `src/adapters/spi/kafka/source_writer.rs:21-110`.

**Bundled source.** Plan record roots by qualified name, reject duplicates,
missing dependencies, cycles and ambiguous path aliases, compile in dependency
order and inline references for registration under the fullname. Resolve path
suffixes or use the supplied reference directly with RecordNameStrategy.
The startup registration ID alone does not pin the writer. With neither
published writer nor schema reference the adapter serializes plain JSON.
Vision's raw Avro reader rejects that format. See
`src/adapters/spi/kafka/producer.rs:134-244,317-383,507-544`.

Both Avro branches recursively serialize JSON numbers as signed i64 or
floating f64 and reject out-of-range integers. Preserve nested values and
union resolution. Prepare all records before sending. Require a nonempty
batch, 1 through 983040 bytes per encoded value and at most 134217728 bytes
across values before headers. Local datum incompatibility is an invalid
record. Registry and writer identity failures must remain distinguishable
from rejected data. Keep raw values and registry diagnostics private.
See `src/adapters/spi/kafka/producer.rs:444-503` and `src/application/mod.rs:359-412`.

### Kafka envelope

The Avro value is byte `00`, four bytes of unsigned big-endian Registry ID,
then exactly one binary Avro datum. No container, extra length, trailing
bytes or text transformation. Use the published topic and observation key.
Emit optional W3C `traceparent` and `tracestate`, then one UTF-8 value each
for `galadril-tenant-id`, `galadril-pipeline-id` and
`galadril-pipeline-revision`. Intake accepts ASCII letters, digits, underscore
and hyphen with lengths 1–64 for tenant and 1–128 for pipeline and revision.
Append exactly one binary 32-byte `galadril-ingestion-mac`.
See `src/domain/ports.rs:12-46,67-81,128-135`, `src/telemetry.rs:41-58`
and `src/adapters/spi/kafka/producer.rs:100-109,546-590`.

```text
L(bytes) = u64be(byte_count(bytes)) || bytes
message  = ASCII("galadril.ingestion.v1")
           || L(UTF8(topic)) || L(key_bytes) || L(UTF8(tenant))
           || L(UTF8(pipeline)) || L(UTF8(revision)) || L(value_bytes)
tag      = HMAC-SHA256(delivery_key, message)
```

The domain has no length prefix or terminator. Include the frame header in
the value. The same rule covers the JSON branch's actual bytes. Trace
headers, partition, offset and broker timestamp are outside the MAC.
Embedded lineage fields inside the value are covered. Sign the final bytes
once and send those bytes unchanged. The producer uses `acks=all`, a 5 s
message timeout and 5 s enqueue timeout. Acknowledgements provide no atomic
transaction with Gateway. Share `platform/ingestion/delivery/lib.rs:38-84`
for signing and verification. Keep the 32-byte delivery key separate from
the permit and GOL issuer keys. Follow the coordinated drain and restart
procedure in `services/intake/README.md:37-71` for key changes.

## Receiver checks and deferred effects

Vision parses identity names case-insensitively and rejects duplicates,
missing, null, malformed UTF-8 or invalid coordinates. It requires a known
publication, actual broker key and payload, and exactly one non-null MAC
across case variants. It compares the recomputed tag in constant time for
equal lengths before schema lookup. It requires magic zero, a complete ID,
at most 1 MiB, a record root, object output and complete datum consumption.
See `platform/vision/rust/src/domain/command/admission.rs:56-87` and
`platform/vision/rust/src/adapters/kafka/ingress.rs:49,320-446,856-928`.

Match the topic and source using `observation.source.source_id` when the
observation is present and non-null, otherwise top-level `source`.
A pinned route needs the matching hint, fullname, document identity and
compiled structure. A pinned hint blocks legacy fallback. A legacy route
uses the mounted fullname and requires disambiguation when several match.
A valid MAC does not prove a grant, freshness or semantic key uniqueness.

Gateway derives the stable locator from tenant, object key and delegation
under its own domain-separated signer. Redemption binds the journal hash,
tenant, raw object, pipeline, revision, entry block and symbol. A matching
read reservation can temporarily make restoration unavailable. Restoration
requires Publishing or Published, current route and renewed transfer access
before creating a local admission. See
`services/gateway/src/application/usecases/gol/receipts.rs:830-851` and
`services/gateway/src/application/usecases/gol/host/delivery.rs:26-57,107-196`.

Vision authorizes before claim, requires a handoff issuer for scientific
input, binds the command digest where required and gates command and lineage
publication. Explicit retirement and classified invalid records can settle
as rejected. Generic authorization errors do not establish retirement.
On a schema cache miss, a non-retriable converter error becomes `Frame`
and settles as a rejected record. A retriable one becomes
`SchemaUnavailable` and exits before commit. See
`platform/vision/rust/src/adapters/kafka/ingress.rs:101-116,412-440,615-655,690-791`.

## Regression evidence and migration checks

| Existing evidence | Scope |
| --- | --- |
| `//platform/ingestion/delivery:delivery_test`, `platform/ingestion/delivery/lib.rs:93` | Tampered fields and ambiguous tags |
| `//services/intake:intake_test`, `src/adapters/spi/kafka/producer.rs:617,808,931,1056,1089,1226`, `src/adapters/spi/kafka/source_writer.rs:117` | Bundles, precision, dependency resolution, safe failures, mock broker headers and MAC on the JSON branch |
| `src/adapters/spi/permits.rs:126`, `src/domain/ports.rs:522`, `src/application/mod.rs:440`, `src/adapters/spi/storage/s3.rs:342,377,412` | Permit responses, forged hints, authz replacement, absence, conditional reads and bucket scope |
| `//services/intake:pipeline_integration_test`, `tests/pipeline_integration_tests.rs:84,349,516` | Mocked lifecycle, secondary inputs, refusal, changed bytes and retired pins |
| `//services/intake:redpanda_test`, `src/adapters/spi/kafka/producer_source_release_tests.rs:18-32`, `src/adapters/spi/kafka/consumer_mail_tests.rs:138` | Two SignalProbe versions sharing topic and fullname, admitted Avro mail and notification offsets. The dedicated target provisions loopback Redpanda and Schema Registry for both otherwise ignored cases. |
| `services/gateway/src/domain/upload.rs:427,539,561`, `services/gateway/tests/support/gol_upload.rs:587`, `services/gateway/src/application/usecases/gol/host.rs:3229` | Exclusive leases, invalid records, promotion evidence and locator scope |
| `platform/vision/rust/tests/unit/ingress/kafka.rs:31,231,269,334,396,440`, `platform/vision/rust/tests/unit/ingress/observation.rs:49,89` | Frame, pin, attestation, retirement, normalization and cross-tenant negatives |

Before replacing transport, compare synthetic Rust and candidate records at
the broker using fixed Registry IDs, clocks, traces and fixture keys. Check
the actual byte key, value, identity header multiplicity and tag. Include
nested numbers, optional unions and same-name revisions. Verify that every
intended Avro frame passes the unchanged receiver. Avro map order and changing
lineage can affect bytes, so verify the tag against each captured frame.

Independently mutate each MAC input, duplicate a header with different case,
supply null and text tags, change the ID, append trailing bytes and test a
validly authenticated wrong writer. Exercise revocation between batches,
a crash after broker acknowledgement, an expired lease, and revocation
after signing but before redemption. Assert terminal versus retry outcomes,
no unauthorized downstream effects and stable replay IDs. These are proposed
cross-transport acceptance cases, beyond the source evidence above.
