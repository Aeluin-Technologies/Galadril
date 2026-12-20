# JVM to Rust qualification

`//services/intake-kotlin/interop:gol_interop_test` runs JUnit on the JVM
and launches a private, test-only Rust binary from Bazel runfiles. Run it
through the same pinned BuildBuddy remote execution configuration as the
Intake tests. The compiler link is `//platform/ontology/rust:ontology`.
There is no standalone compiler CLI or JVM binding in that package.
The existing Rust Intake dependencies for [delivery](../../../platform/ingestion/delivery/BUILD.bazel)
and [structured ingestion](../../../platform/ingestion/structured/BUILD.bazel)
restrict visibility. This test leaves both boundaries intact.

One child reads one synthetic UTF-8 module of at most 1,024 bytes from
stdin. A single extra byte detects overflow. Rust owns the buffer until
the shared parser and semantic analyzer finish. Only exit status crosses
back to the JVM. The Kotlin test requires success (0), syntax rejection
(20) and a type mismatch (21) in separate cases derived from the
[compiler tests](../../../platform/ontology/rust/tests/semantic.rs).
Other statuses, a failed launch or a five-second wait timeout fail the
test. Cleanup terminates any remaining child. No external modules,
tenant data, credentials, network clients or Registry publication are
involved. Never pass protected source through this fixture.

This checks process interoperability and diagnostic handling only.
It supplies no authority for ingestion. Production must consume authorized
Registry projections pinned to tenant, module, version, revision,
generation and symbol identity. Gateway admission and live effect checks
remain required.

## Native qualification still required

The probe provides no JNI, FFM or in-process ABI evidence. Before adopting
a native interface, fix the ABI version, length and encoding checks,
allocation and release ownership, thread confinement, cancellation and
panic containment. Exercise malformed input, repeated calls, concurrent
teardown and leak checks against the packaged libraries on every target
architecture. For a Quarkus native executable also verify reachability
metadata and library loading in the final image. Run JVM and native
parity tests through BuildBuddy with the same fixtures, then qualify
authorization, replay, resource bounds and failure recovery separately.
