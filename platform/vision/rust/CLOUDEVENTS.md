# Intake source records in Vision

The Kafka ingress accepts the existing signed Intake record and a restricted
CloudEvents 1.0 binary profile. The value in both cases is the original
Confluent Avro frame, including the magic byte and writer ID. Vision rejects
JSON, structured CloudEvents, trailing data and non-record writers.
A source that still publishes plain JSON needs an Avro contract before Vision
can consume it.

| Kafka header | Exact UTF-8 bytes |
| --- | --- |
| `ce_specversion` | `1.0` |
| `ce_id` | The Kafka key, a lowercase hyphenated RFC UUIDv5 observation ID |
| `ce_source` | `urn:galadril:intake` |
| `ce_type` | `io.galadril.ingestion.observation.v1` |
| `content-type` | `application/avro` |

Presence of any `ce_` header or `content-type` (including case variants)
requires all five exact names and values once each. Vision rejects nulls,
duplicates, aliases and additional CloudEvents attributes before schema
resolution. Header order is immaterial.

## Trust and replay

[Delivery v1](../../ingestion/delivery/lib.rs) authenticates the exact topic,
Kafka key, tenant, pipeline, revision and complete value. The receiver verifies
the single binary MAC and compares `ce_id` byte for byte with that authenticated
key. The other four attributes are protocol constants. The MAC does not cover
their presence. An intermediary can strip all five headers or reconstruct
them for a compatible signed record. Both representations must pass identical
publication, source, schema and live Gateway admission checks. Never grant
authority, select a handler or infer the producing runtime from the headers.
Trace context, timestamps, offsets and partition numbers convey no rights.

The observation key is stable across redelivery. A key alone cannot
identify a unique effect across tenants, publications or steps. Preserve
command admission and idempotence at each effect boundary. Rejection of a
malformed envelope follows the existing terminal invalid-header path.
A retryable Schema Registry outage still leaves the offset unsettled.

See [wire identity](../../../services/intake/WIRE.md) for the observation
derivation and framing. The receiver's regression cases live in
[Kafka ingress tests](tests/unit/ingress/kafka.rs) under
`//platform/vision/rust:vision_test`.
