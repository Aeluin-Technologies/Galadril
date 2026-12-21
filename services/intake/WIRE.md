# Bronze wire contracts

## Gateway v2

The [permit client](../../platform/ingestion/bronze/src/adapters/spi/permits.rs)
sends one bearer credential over the private workload channel. Keep it
isolated from browsers, acquisition workers and plugins. The
[Gateway endpoint](../gateway/src/adapters/inbound/graphql/permit.rs)
requires exactly one `x-galadril-ingestion-contract: 2` header on every
POST to `/internal/ingestion/permit`. No version negotiation is available.

Bind the notification to [validated storage evidence](../../platform/ingestion/bronze/src/application/evidence.rs)
before requesting read admission. Carry the original marker, issuer,
owner, delegation, object key, tenant, quoted ETag, size, media type,
SHA-256 and attempt ID unchanged across phases. Only read yields a runtime
locator. Check the pipeline, revision and source on every receipt.

| Response | Caller obligation |
| --- | --- |
| 200 | Accept at most 8192 bytes and decode the exact permit and binding. |
| 204 | End the attempt without a grant. Do not send further records. |
| 409 | Retry the same attempt with the bounded conflict schedule. Fence on exhaustion. |
| Other, incomplete or ambiguous | Stop publication and leave the notification pending. |

A 200 must supply both `permit` and `binding`. The latter
contains `tenant`, `ontology_id`, `symbol_key`, `generation`,
`source_revision`, `block_id` and `fingerprint`. The
[Rust projection decoder](bindings/src/gol.rs) validates
the tenant and qualified symbol, parses canonical identities and compares
subsequent projections to the read projection. A missing, foreign, malformed
or changed projection leaves the offset unsettled. There is no downgrade
to a bare grant. A 204 still ends the attempt without a grant. Projection
equality cannot replace Gateway's live authorization.

Renew the publish reservation before sending, at 32 records or one second,
whichever comes first. Recheck the window after transfer. Report published
only when the broker has acknowledged every frame. Deterministic content
errors can enter rejected. An unresolved writer or uncertain receipt cannot.

## Record identity and authority projection

Let `U(s)` be the standard hyphenated UUIDv5 string for the URL namespace
and UTF-8 bytes of `s`. Concatenation here uses literal delimiters and the
original key. See [lineage](../../platform/ingestion/bronze/src/application/layers.rs).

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
[SignalProbe](../../platform/ingestion/bronze/tests/signalprobe_reading.avsc).

## Writer and exact bytes

Every ingestion source must identify its writer with a nonblank
`schema_path`. For a published schema supply both `source_schema` and
`source_schema_document`. The [versioned writer](../../platform/ingestion/bronze/src/adapters/spi/kafka/schema/source_writer.rs)
registers a self-contained document under its digest, reads back the
returned ID and checks identity. Never substitute a later document by
fullname. The [bundled writer](../../platform/ingestion/bronze/src/adapters/spi/kafka/schema.rs)
registers schemas in dependency order. Both ends accept `name.avsc`,
`avro/name.avsc` and `schemas/avro/name.avsc` for the same mounted record.
Use unique basenames and preserve the public names on a Kubernetes projected
volume. No path outside this set can select a Schema Registry subject by
name. Keep both mounts immutable and provision the same record definitions.

[KafkaLane](src/main/kotlin/galadril/intake/adapter/KafkaLane.kt) emits a
fresh binary exchange. The value carries the Confluent magic byte, big-endian
writer ID and Avro datum. Require exactly one tenant, pipeline, revision and
binary MAC header and all five [CloudEvents headers](../../platform/vision/rust/CLOUDEVENTS.md).
The [MAC](../../platform/ingestion/delivery/lib.rs) covers the exact topic,
Kafka key, tenant, pipeline, revision and complete frame. No header can relax
live admission. Keep raw values, locators, credentials and registry diagnostics
out of telemetry. Forward validated W3C carriers separately.

See [provisioning](README.md#operator-provisioning) for key separation and
[dependent consumers](CONSUMERS.md) for settlement and replay.
