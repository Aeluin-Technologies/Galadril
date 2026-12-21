# Kotlin engineering gates

The [Intake service](../../../services/intake-kotlin/README.md) is the
first Kotlin package. Run these commands at the repository root inside
a Linux x86-64 BuildBuddy runner with the workspace remote configuration.
The [engineering job](../../../.github/workflows/bazel.yaml) runs the
compiler controls separately because the three deliberately invalid
libraries must fail to build with specific diagnostics.

```sh
bash build/quality/kotlin/verify.sh --config=ci --config=ci-test
bazel test --config=ci --config=ci-test --keep_going --nocache_test_results \
  //build/quality/kotlin/... //services/intake-kotlin/... \
  //services/intake:intake_test //services/intake:pipeline_integration_test \
  //services/intake:redpanda_test //platform/ingestion/bronze:bronze_test \
  //platform/ingestion/delivery:delivery_test //platform/ingestion/structured:all
bazel test //... --config=ci --config=ci-test --keep_going
```

The first command requires a successful composition build. It checks explicit
API declarations, rejection of a compiler warning and isolation from Camel.
It also checks the mandatory test labels for deletion or a `manual` tag,
verifies strict compiler options and compares Git's Kotlin inventory against
compile inputs and lint inputs. Only the five named compiler and Dokka
fixtures have a separate path. New Kotlin packages need corresponding source,
test, architecture and measurement inputs in the same change.

## Toolchain decision

[Bazel 9.3.0](../../../.bazelversion) owns compilation, packaging, testing
and measurement. [Bzlmod](../../modules/kotlin.MODULE.bazel) selects the
following combination. These versions describe the tested set, including
platform overrides, and should be upgraded together.

| Layer | Selection and reason |
| --- | --- |
| Java and Kotlin | `rules_java` 9.6.1, [rules_kotlin](https://github.com/bazel-contrib/rules_kotlin) 2.3.20, Kotlin compiler and stdlib 2.3.20, JVM target 21 and downloaded JDK 21 for application and tool transitions. The platform resolves Kotlin reflection at 2.3.10. |
| Runtime | [Quarkus platform 3.33.5](https://repo.maven.apache.org/maven2/io/quarkus/platform/quarkus-camel-bom/3.33.5/quarkus-camel-bom-3.33.5.pom) aligns [Camel Quarkus 3.33](https://camel.apache.org/camel-quarkus/3.33.x/index.html) at 3.33.4 with Camel 4.18.5. Use the exact platform BOM for patch versions. The consumer uses Kafka. The synthetic preview uses Direct. |
| Packaging | [rules_quarkus 1.0.2](https://github.com/quarkusio/quarkus-bazel-rules/tree/v1.0.2) performs augmentation. [rules_graalvm 0.12.0](https://registry.bazel.build/modules/rules_graalvm/0.12.0/) supplies GraalVM Community JDK 25.0.3 for Native Image. The native action uses the Linux execution image's C compiler. |
| Classpaths | `rules_jvm_external` 6.10 locks application, Dokka and test graphs individually. Keeping JUnit Jupiter 5.12.2 and Platform 1.12.2 separate avoids the platform upgrade to JUnit 6. Kotest Property 5.9.1 runs inside Jupiter. |
| Static analysis | ktlint 1.5.0 and Detekt 2.0.0-alpha.3. Detekt is a **prerelease build tool**. The [compatibility table](https://detekt.dev/docs/introduction/compatibility/) places stable 1.23.8 on Kotlin 2.0.21. The listener requires the K2 analysis API and [full type resolution](https://detekt.dev/docs/gettingstarted/type-resolution/). Requalify all fixtures before replacing it. |

[Strict compiler options](../../kotlin/BUILD.bazel) apply to every library
via the [workspace macro](../../kotlin/defs.bzl). Keep Java nullability
strict, explicit API mode strict and warnings fatal. Compiler checks and
the diagnostic controls are complementary.

## What a successful test establishes

| Target under `//build/quality/kotlin` | Enforcement and controls |
| --- | --- |
| `lint:policy_test`, `lint:controls_test` | The [listener](lint/PolicyListener.java) runs before suppression, resolves names and inferred types against Bazel's external classpath, and emits one receipt per input. The runner compares every path, rejects compiler errors and requires clean ktlint output. Controls require actual named diagnostics for an unresolved symbol, a redundant safe call, formatting and each policy family. |
| `docs:dokka_test`, `docs:dokka_controls_test` | Dokka 2.2.0 runs offline with undocumented public API warnings fatal. Require a rendered index and package list. Fixtures check a rendered description and a specific missing declaration. The [policy](lint/Policy.java) also requires technical English KDoc sections headed `Invariant:`, `Errors:` and `Safety:`. Reviewers verify language, accuracy, constructor and resource contracts. |
| `duplication:dryer_test`, `duplication:controls_test` | [Pinned Dryer and grammar](duplication/dryer.MODULE.bazel) use a [Kotlin function extractor](duplication/kotlin.patch). Compare declarations of at least four lines and 20 nodes at similarity 0.8. Nested closures stay in their parent. Renamed clones, same-file expression bodies, malformed Kotlin and empty scope must fail. Independent functions must pass. |
| `metrics:coverage_test`, `metrics:mutation_test`, `metrics:controls_test` | Measure compiled production code, match sources and every reported mutation, and reject insufficient evidence as described below. Controls include stale class data, synthetic constructors, missing lines, wrong descriptors, high CRAP, empty results and non-killed mutants. |

The policy rejects unsafe null assertions, explicit casts, unchecked narrowing,
discarded values, suppression directives, detached work, uncontrolled exception
patterns, dangerous process and reflection APIs, direct native entry points
and dynamic routing calls. The only parameterized endpoint lookups permitted
by the policy are two typed Kafka literals in `KafkaLane.kt`. A separate
negative control supplies a variable URI. Kotlin may start the Rust compiler
probe only in the interop fixture. The production child lifecycle belongs
to the reviewed Java channel.
The checks have a finite API vocabulary. Review new libraries, inherited Java
methods, route builders and exception boundaries for equivalent operations.

`//services/intake-kotlin:foundation_test` runs the behavior and property tests
and [ArchUnit 1.4.1 rules](../../../services/intake-kotlin/src/test/kotlin/galadril/intake/ArchitectureTest.kt).
The core has an explicit dependency allowlist. Negative fixtures exercise
outward dependencies, filesystem and environment access. Separate targets
launch the JVM and native packages and exercise the [Rust GOL boundary](../../../services/intake-kotlin/interop/README.md).

The [runtime observation tests](../../../services/intake-kotlin/runtime/observability/BUILD.bazel)
exercise the normal OTLP chain, including Grafana, with both packaged
images. The Java bridge tests cover the W3C span lifetime, registry and
channel failures. These are separate from Kotlin JaCoCo and PIT. Compare
the [full Vision scenarios](../../../tests/e2e/README.md#bronze-comparison)
for real admission, broker and projection evidence.

The JVM package uses [a checked fast-jar layout](../../../services/intake-kotlin/runtime/fast_jar.bzl).
The trace SDK contains an embedded POM for its shaded JCTools classes.
The [1.0.2 assembler](https://github.com/quarkusio/quarkus-bazel-rules/blob/v1.0.2/quarkifier/src/main/java/io/quarkus/quarkifier/augmentation/FastJarAssembler.java)
can mistake that archive for the separate JCTools dependency of Mutiny.
Compare both outputs with Bazel's locked runtime inputs. Repair only an
exact duplicate of the SDK jar. Fail on any other mismatch. Repeat the
identity and export checks when upgrading the bridge or packaging rules.

## Reading measurements

[Campaign](metrics/Campaign.java) loads the four production jars and the
test jar from the Bazel action. Look in the BuildBuddy test logs for SHA-256
receipts, method descriptors and line numbers. Test outputs contain
`jacoco.exec`, `mutations.xml` and the Dokka site under their respective
targets. Preserve these files alongside the same invocation's jars and
sources when comparing revisions.

Use the [workspace collector](../collect-coverage.sh) for aggregate LCOV.
It instruments all packages and test targets. Keep its full
`--instrumentation_filter=//...` and `--instrument_test_targets` for this
suite. Under Bazel coverage the behavior tests execute offline probes.
ArchUnit, the Detekt plugin subprocess and Quarkus packaging consume the
[paired originals](../../kotlin/OriginalJar.java) from the very same archives.
A missing pair fails the build, including when a partial instrumentation
filter leaves a whole input jar uninstrumented. The metrics subprocess
uses the original classes for its own probe or mutation pass. The parent
uses Bazel's bundled JaCoCo core during global collection to avoid loading
two incompatible ASM implementations. Ordinary tests use the locked core.

See the [measurement rules](metrics/README.md) for CRAP thresholds,
source attribution, compiler-generated instructions and required mutations.
Native execution has separate smoke evidence.

## Dependency updates

CI uses `--lockfile_mode=error`. Prepare a dependency update on a disposable
BuildBuddy runner. Change the declarations first, then refresh the relevant
locks and review version, repository and digest changes.

```sh
for repo in maven kotlin_test_maven dokka_maven; do
  REPIN=1 bazel run --config=remote --lockfile_mode=update \
    --repo_env=COURSIER_CACHE="$HOME/.cache/coursier/v1" "@$repo//:pin"
done
```

Review the three JSON locks in [build/kotlin](../../kotlin/) together with
[MODULE.bazel.lock](../../../MODULE.bazel.lock). The [repository rule patch](../../patches/quarkus_artifacts.patch)
verifies runtime discovery against the Maven lock and checks the additional
deployment and conditional jars, catalogs, platform properties and tool jar
against [augmentation.sha256](../../kotlin/augmentation.sha256). It leaves
Camel and Quarkus implementation code unchanged. A change to this graph
requires independent review of the upstream resolution on the target
platform. Collect the paths relative to the generated Quarkus repository,
verify their origins and hashes, and update the manifest in sorted order.
Never accept a failed verification as a new baseline. Run the locked
tests again and check that changing a single digest fails resolution.

Repository setup needs access to upstream registries and `sha256sum`.
The native toolchain and platform-specific augmentation are qualified on
Linux x86-64 only. There is no claim of an offline cold build, bit-for-bit
identical native images, ARM compatibility or a production security boundary.
