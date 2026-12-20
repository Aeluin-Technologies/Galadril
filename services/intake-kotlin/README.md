# Kotlin Intake qualification preview

[Rust Intake](../intake/README.md) is the sole deployed Bronze engine.
This package has no deployment target, broker consumer, HTTP listener,
storage adapter or credentials. It does not interpret Registry or GOL data.
[Migration baseline](../intake/MIGRATION.md) · [Wire contracts](../intake/WIRE.md) ·
[Callers and consumers](../intake/CONSUMERS.md)

## Observable contract

A compiled Quarkus command runs one synthetic request and exits. It starts
the injected Camel runtime with no arguments, sends the integer 33 to
`direct:intake-preview`, requires a typed plan for two batches, logs
`Intake preview passed` once and returns zero. Failure to acquire a producer
or an unexpected outcome returns one. Framework exceptions propagate to
Quarkus. The command closes its producer before stopping the runtime, including
on failure. A custom Quarkus entry point owns startup in this version of
[Camel Quarkus command mode](https://camel.apache.org/camel-quarkus/3.33.x/user-guide/command-mode.html).

The batch size of 32 is a fixture for integer boundary tests. It conveys no
permit lifetime, delivery authorization or broker semantics. Tests exercise
zero, negative and absent counts, strings that would be convertible to
numbers, exact batch boundaries and the largest signed 32-bit count. The
seeded property checks minimal sufficient capacity over 512 pairs of valid
and invalid inputs. The result carries no exchange, headers or storage data.

| Bazel library | Responsibility | Allowed application edges |
| --- | --- | --- |
| `:domain` | Construct positive counts and compute the minimum batch count without overflow | None |
| `:application` | Return a plan or typed rejection | Domain |
| `:adapter` | Register the direct endpoint and validate the exchange body | Application |
| `:composition` | Construct the use case, wire CDI, run the command and own resources | Application and adapter |

The domain and application have no Camel, Quarkus, Kafka, storage or
compiler dependencies. The route has one local processor, performs no
dynamic endpoint expansion and uses no input headers to select a resource.
A direct endpoint provides no security isolation. Do not bind it to a
caller-controlled URI, plugin script, external payload or ambient tenant.

## Executable evidence

Run the [Kotlin gates](../../build/quality/kotlin/README.md) in BuildBuddy.
`//services/intake-kotlin/runtime:preview` and `:preview_native` are the
packaged JVM and native binaries. The matching `:jvm_test` and `:native_test`
launch the actual artifacts and check both exit status and the success event.
The [Rust probe](interop/README.md) checks the JVM process boundary separately.
Neither the preview nor that probe implements production admission, revocation,
Avro signing, recovery or a native ABI. Keep the existing publisher as the
only owner until the migration scenarios have independent evidence.
