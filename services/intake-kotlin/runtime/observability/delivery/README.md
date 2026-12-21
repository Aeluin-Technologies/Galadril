# Vision delivery check

The JVM and native observability fixtures mount the test-only Vision executable
on their isolated network. The [fixture](../../../../../platform/vision/rust/tests/unit/ingress/kafka.rs)
uses the production Kafka decoder, temporary delivery key, mounted writer
schemas and real Schema Registry. It constructs one independent publication
for the simulated Registry pin. The exact test selector and positive receipt
prevent the Rust test runner from silently succeeding on an empty filter.

The verifier uses explicit assignment without offset commits. It requires a
single partition starting at offset zero, contiguous offsets and the same
high watermark before and after the read. Every entry must be a binary
CloudEvent with a valid MAC. The decoder must produce one command with the
expected storage URI, live fixture handle and isolated authorization metadata.
The original object digest, row ID, content and deterministic observation key
must agree. The reference set includes the recovered attempt and excludes
denied and rejected inputs.

The scenario stops at command construction. It does not redeem a live
Gateway admission or publish a downstream Vision command. The exact count
is an assertion for this scheduled failure sequence. It provides no general
exactly-once guarantee.
