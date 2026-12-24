# JVM to Rust qualification

`//services/intake/interop:gol_interop_test` runs JUnit on the JVM
and launches a private, test-only Rust binary from Bazel runfiles. Run it
through the same pinned BuildBuddy remote execution configuration as the
Intake tests. The compiler link is `@crates//:galadril-ontology`.
There is no standalone compiler CLI or JVM binding in that package.
The Rust binding dependencies for [delivery](../../../platform/ingestion/delivery/BUILD.bazel)
and [structured ingestion](../../../platform/ingestion/structured/BUILD.bazel)
restrict visibility. This test leaves both boundaries intact.

One child reads one synthetic UTF-8 module of at most 1,024 bytes from
stdin. A single extra byte detects overflow. Rust owns the buffer until
the shared parser and semantic analyzer finish. Only exit status crosses
back to the JVM. The Kotlin test requires success (0), syntax rejection
(20) and a type mismatch (21) in separate cases derived from the
[compiler tests](https://github.com/Aeluin-Technologies/GOL/blob/924829f5bc0c554be6751de0d3348c666c0bbaeb/rust/tests/semantic.rs).
Other statuses, a failed launch or a five-second wait timeout fail the
test. Cleanup terminates any remaining child. No external modules,
tenant data, credentials, network clients or Registry publication are
involved. Never pass protected source through this fixture.

This checks process interoperability and diagnostic handling only.
It supplies no authority for ingestion. Production must consume authorized
Registry projections pinned to tenant, module, version, revision,
generation and symbol identity. Gateway admission and live effect checks
remain required.

## Runtime qualification

The [Bronze binding](../bindings/README.md) runs in a private child of
both JVM and Native Intake. It consumes Gateway's journal projection,
retains the original grant and checks subsequent replies with canonical
Rust GOL types. It never accepts a module for compilation. The compiler
fixture above stays test-only.

The [packaged probes](../runtime/smoke.sh) run concurrent sessions and
exercise repeated projection acceptance and rejection. The [image
tests](../runtime/image.sh) check the executable, connector startup and
consumer handover. Use the [integration tests](../../../tests/e2e/README.md#camel-bronze-qualification)
for actual permits, publication and Vision delivery. These results cover
the GOL process protocol on Linux x86-64. No JNI or FFM ABI connects
Intake to GOL. The Kafka client's [Snappy library](../README.md#operating-limits)
is a separate native dependency. Cross-architecture parity and leak
freedom over an unbounded lifetime remain unverified.
