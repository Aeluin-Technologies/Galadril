# Galadril engineering gates

Run the checks from the repository root. CI uses the checked-in Bazel versions
and passes its BuildBuddy credentials through the existing remote configuration.
The native document compiler and browser tests need the supported Linux
execution platforms.
The CI configuration enforces `--lockfile_mode=error`. Refresh dependency
metadata in a dedicated update and review the resulting lockfile diff.

| Gate | Command |
| --- | --- |
| Behavior, invariants, architecture unit tests, frontend format/lint/type checks | `bazel test //...` |
| Workspace architecture and Python suppression policy | `bazel run //build/quality:check -- architecture` |
| Python Ruff and BasedPyright | `bazel run //build/quality:python_check -- python` |
| Rustfmt, Clippy and Rustc | `bazel build --config=engineering-rust <first-party Rust binary, library and test targets>` |
| Rustdoc and doctests | `bazel build //build/quality:rust_docs` and the normal Bazel tests |
| Intentional Rust violations | `bash build/quality/fixtures/verify-rust.sh` |
| Kotlin compiler diagnostics and source ownership | `bash build/quality/kotlin/verify.sh --config=ci --config=ci-test` |
| [Kotlin analysis, measurements and Camel Quarkus](kotlin/README.md) | `bazel test --config=ci --config=ci-test //build/quality/kotlin/... //services/intake/...` |
| Intentional Python, coverage and architecture violations | `bazel test //build/quality:check_test` |
| Intentional TypeScript and Vue TSC violations | `bazel test //front/dashboard:ui_policy_test` |

The [Rust policy](RUST.md) describes the checks and exception boundaries.
The CI workflow selects the Rust target set, runs the checks as required jobs
for publication, and propagates command failures. The gate tests verify named
diagnostics so that setup failures cannot satisfy the deliberate-violation cases.
The Clippy gate requires RFC 1574 `# Errors`, `# Panics` and `# Safety`
sections where applicable. The negative control checks each lint by name.
Critical crates strengthen the three documentation lints to `forbid` at a
crate or parent module boundary. Gateway applies all three to its application,
domain and outbound adapters. Juniper and Pest expansions keep the applicable
repository-level `deny` where their generated attributes conflict with
`forbid`. Intake uses the repository-level `deny` for all three lints.
Architecture checks enforce inward imports in named domain and application
layers, the shared UI boundary, the host/plugin checks in `//tests/architecture`,
and Python and Vue type-suppression directives. Domain modeling, vertical separation,
lifetime design and design-level coupling still require code review.

Ruff and BasedPyright consume the existing uv lock and Bazel Python environment.
GitHub CI runs `python-ci --output <path>`. Ruff remains blocking. BasedPyright
uses the strict project configuration and emits annotations for its source
diagnostics. CI uploads the analyzer's complete JSON. Analyzer execution or
configuration failures and invalid or missing reports fail the check. The
local `python` and `python-diagnostics` commands retain strict exit statuses.
The frontend uses the existing pnpm lock and Bazel Node toolchain. Nuxt-generated
typing runs in isolated temporary directories. The UI, dashboard and
infrastructure tools check first-party TypeScript and Vue through typed ESLint,
Prettier, Vue TSC or TSC. Rust uses the existing rules_rust aspects and toolchain.
Generated bindings and vendored HippoRAG sources retain their dedicated build
and contract checks. The intentionally invalid fixtures are checked by the
negative tests. An exclusion or diagnostic exception requires specific evidence
and review, with the original behavior and gate coverage preserved.

## Python typing batches

Use the strict analyzer's JSON from a BuildBuddy job as the input for a batch.
The report command shares the Python gate's configuration, interpreter, and
source selection. It returns BasedPyright's exit status and retains the JSON
when existing diagnostics fail the gate.

```sh
bazel run --config=ci --config=ci-test --lockfile_mode=error \
  //build/quality:python_check -- python-diagnostics --output /tmp/python-before.json
bazel run --config=ci --config=ci-test --lockfile_mode=error \
  //build/quality:typing_batch -- classify /tmp/python-before.json \
  --report-root /home/buildbuddy/workspace/repo-root
```

Run Pyrefly 1.5.2 against selected files in a disposable checkout. Start with
`pyrefly infer --dry-run --containers=false --imports=false PATH` and review
arguments against callers and declared dependency contracts. For unresolved
runtime contracts, run RightTyper 0.2.0 against a representative exercise driver
with `--no-output-files`. Inspect the branches exercised and reject overly
specific runtime types. MonkeyType 23.3.0 can cross-check call traces by emitting
`monkeytype stub MODULE` for review in a disposable checkout.

Use `python-sources` on `//build/quality:python_check` to emit the exact
first-party manifest. Copy those files to a snapshot directory and to an
inference directory. Run Pyrefly on the inference copy, with the project
import roots supplied as search paths. Never run annotation inference in the
original checkout. The audit reads both copies and only repairs source files
that still match the snapshot.

```sh
bazel run --config=ci --config=ci-test --lockfile_mode=error \
  //build/quality:typing_batch -- inference /tmp/python-before.json \
  --report-root /home/buildbuddy/workspace/repo-root \
  --snapshot /tmp/python-original --candidates /tmp/python-inferred \
  --stats /tmp/python-proposals.json > /tmp/typing.patch
```

| Inferred type | Contractual spelling | Evidence required |
| --- | --- | --- |
| `pathlib.PosixPath` or `pathlib.WindowsPath` | `pathlib.Path` | The parameter is used as a path. |
| `list[T]` | `collections.abc.Sequence[T]` | The parameter is read by index. |
| `dict[K, V]` | `collections.abc.Mapping[K, V]` | The parameter is read by key or through the mapping API. |
| A supported scalar | The same scalar | The function and its callers are local to an enclosing function. |
| An ignored callback argument | `object` | The nested callback never reads the argument. |

The audit records raw and normalized types, acceptance or rejection reasons,
and file locations. A normalized type becomes a proposed contract only when
the existing operations support it and BasedPyright identifies a missing
annotation. Existing annotations stay intact. Use `--origin observed` to audit
runtime annotations without applying them. Such observations can inform a
semantic review of domain classes, callables and protocols.

For the deterministic structlog batch, LibCST updates simple imports whose
only use is the logger factory. Ruff runs on the proposed text before anything
is written. The command emits a patch by default. Review it and repeat with
`--apply` to write the same patch. Use repository-relative file paths and the
checkout root recorded in the source report.

```sh
bazel run --config=ci --config=ci-test --lockfile_mode=error \
  //build/quality:typing_batch -- structlog /tmp/python-before.json \
  --report-root /home/buildbuddy/workspace/repo-root \
  --path machine-learning/eru/src/eru/documents.py > /tmp/typing.patch
```

Capture a second strict JSON report on BuildBuddy after applying the batch.
Pass `--after /tmp/python-after.json` to `classify` to retain both sets of
counts by rule, file and area. Use `--after-root` if the checkout roots differ.
Use the resolved and introduced counts to identify possible regressions, then
replay consumer tests.
HippoRAG remains pinned outside Ruff and Python typing discovery. Its
provenance and benchmark consumers still run in the test suite.

## Coverage and CRAP

The [Kotlin gates](kotlin/README.md#reading-measurements) run a separate
method-level JaCoCo, CRAP and PIT campaign as Bazel tests. The global
coverage run also instruments Kotlin for LCOV. Read the JVM campaign for
Kotlin method scores and mutation results.

GitHub CI uses `crap --warn-high-crap --warn-missing-coverage` to annotate
scores above 30 and functions without measurements. CI retains the complete
report and fails on invalid coverage evidence or failed collection. The default
`crap` command blocks on scores above 30 and missing function measurements.

Run the CI coverage lane from the repository root:

```sh
bash build/quality/collect-coverage.sh /tmp/galadril-coverage --config=ci --config=ci-test
bazel run --config=ci --config=ci-test --lockfile_mode=error \
  //build/quality:check -- crap --warn-high-crap --warn-missing-coverage \
  --artifact /tmp/galadril-coverage --output /tmp/galadril-coverage/crap.json
```

The collector removes any stale combined LCOV before coverage. It retains
Bazel's combined report with a receipt containing the invocation ID, Bazel
version, exit code and source and report digests. Crapper verifies both
digests. A report produced with failing tests is partial and keeps the gate
red. Retrieve the LCOV and receipt together when auditing a BuildBuddy run.
The coverage query includes the fast suite and selected integration tests
on Docker-capable executors. These exercise Registry dependency publication,
Gateway, the document compiler's gRPC transport against the real queue and
object store, PostgreSQL extensions, the Envoy proxy, the Vision SpiceDB
contract and the Vision graph selection rules on Apache AGE. Bazel
writes one combined report.

Playwright collects the Chromium V8 profile for locally built test servers.
The [AST mapper used by Vitest](https://vitest.dev/guide/coverage.html) remaps
the exact browser script against a source map whose first-party content is
checked against the staged Bazel input. Istanbul writes LCOV and the existing
Bazel collector merges it with Node, Rust and Python coverage. An emitted
chunk that Chromium never loaded can contribute real zero-hit executable
points from its compiled AST. A missing or invalid transformation produces
a diagnostic in the browser test's undeclared outputs. Vue template segments
with out-of-line columns remain unmapped while verified SFC script points
retain their coverage. Browser fixtures in development mode can
only measure transformed modules for which the profiler obtained evidence.

The pinned [Crapper](https://github.com/unclebob/crapper) readers preserve
Vue script line numbers. Coverage uses mapped branch points when available
and executable lines otherwise. A zero-hit record means measured zero.
A missing mapping has no score. Declarations without runtime bodies are
explicitly non-applicable. Scores below 10 meet the target. Scores from 10
through 30 require review. The strict command fails on scores above 30 or
missing mappings, and CI reports both as warnings.
The JSON includes function rows and summaries by language, domain and
component. Service and platform groups follow their owning Bazel packages.
Plugin groups follow the Python plugin packages and plugin utility targets.
Coverage and CRAP means use measured functions. Compare independent runs from
the same source fingerprint with `--nocache_test_results` and inspect per-function
differences before treating a change as application test debt.

The current validation state is recorded in [the engineering inventory](INVENTORY.md).
