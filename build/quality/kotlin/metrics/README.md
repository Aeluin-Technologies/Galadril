# Kotlin Intake measurement

Run the three tests together on BuildBuddy.

```sh
bazel test --config=ci --config=ci-test --spawn_strategy=remote --strategy=TestRunner=remote --nocache_test_results //build/quality/kotlin/metrics:all
```

The two live campaigns discover the compiled foundation tests, including their
seeded property checks and in-process Camel route. Bazel supplies the compiled
production and test jars and the production source set from the same action
graph. Each test logs SHA-256 receipts for these jars and Kotlin sources.
The runner replaces the jars with their class files for PIT directory discovery
and uses the same class files for JaCoCo analysis. It accepts no previous report.

* `coverage_test` retains `jacoco.exec` and logs per-method lines, branches,
  complexity and CRAP. With JaCoCo 0.8.13 cyclomatic complexity `C` and
  covered fraction `p`, the score is `C + C² × (1 − p)³`. Use branches
  when present and lines otherwise. Method counters may share lines. Scores from
  10 through 30 require review. Higher scores, missing measurements, mismatched
  class IDs and missed executable source lines fail the gate.
* `mutation_test` runs PIT 1.19.4 with JUnit 5 plugin 1.2.3 and retains
  its XML report. Every reported mutant must have
  a killing test and match a compiled class, method descriptor, source filename
  and method line. The report must include arithmetic mutation in `RowCount.batches`
  and conditional negation in `PreviewBatches.plan`. It must also include
  conditional negation in `Publication.sameRoute`, `Delivery.parse`,
  `Ingest.confirm` and `Ingest.deliver`, and arithmetic and boundary
  mutations in `Ingest.deliver`. These are method-level controls. Review
  the individual mutation locations for the revision check, MAC size
  and reauthorization windows. Authentication itself is tested in Rust.
  An empty campaign or
  any status other than detected `KILLED` fails. PIT's default operators
  and filters define which mutations it attempts.
* `controls_test` checks the decision rules using small bytecode and XML
  fixtures, including stale, missing, unmapped and surviving evidence.

The inventory reports JVM methods individually. Abstract declarations have
no executable code. It records compiler bridges and synthetic accessors separately.
Initialization must match an exact singleton or forwarding instruction sequence
without user logic. The empty private singleton constructor can carry the
object declaration line even though JaCoCo filters it. Branching defaults
require coverage. For Kotlin enums, the inventory checks the enum flag,
superclass, method descriptors and complete instruction sequences of line-free
`values`, `valueOf`, `getEntries` and the synthetic `$values` array builder.
The array builder must read the declared constants in order. A copied method on
a non-enum or an added side effect fails the controls. JaCoCo also filters
the private enum constructor that simply forwards the name and ordinal to
`java.lang.Enum`. The inventory requires exactly those five instructions.
Constructors with additional logic and constant initializers still require
coverage. A synthetic flag alone
does not exempt a method. Source-bearing lambdas remain accountable. A new
compiler lowering, an inline mapping beyond the source file, or a method
filtered out by JaCoCo without a recognized explanation needs review and fails
the measurement. These JVM metrics cover the four foundation libraries only.
They do not measure Rust interoperability fixtures or Quarkus augmentation.
