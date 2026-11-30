# Component conformance

Review every tracked proprietary Rust, Python, TypeScript and Vue source,
including tests, tooling and files without diagnostics. Use the owning Bazel
package or deployable component as the review boundary. Include its public
contracts, build rules and documentation. Review generated code through the
authored schemas, templates and regeneration checks. Record the source revision
and the exact paths or package scope for each completed review.

For each component, trace dependency direction and external input parsing,
check domain types and strict typing, and follow resource ownership and
concurrent state through startup, cancellation and shutdown. Read each file for
idiomatic structure, vertical separation, English contract documentation and
meaningful tests. Record the verification scope and evidence alongside open
findings. `Verified` requires completed source review and successful applicable
checks. Targeted passes and earlier fixes are partial evidence. Record absent
coverage separately from measured zero coverage.

Run targeted Bazel controls on the applicable BuildBuddy executors after each
lot, preserving strict lockfile verification. Use the canonical Bazel LCOV and
Crapper for workspace measurements at significant milestones. Run the complete
presubmit before the conformance pull request.

| Component or queue | State | Review scope and evidence |
| --- | --- | --- |
| Telemetry runtime and contract registry | Verified | All 30 tracked paths in `platform/telemetry` at `a51ba1e61`. Runtime, schema, templates, generation, policy and live OTLP tests reviewed. Targeted tests, checks and coverage evidence below. |
| MCP core | Verified | All nine tracked paths in `platform/mcp` at `eb96b7434`, including the new legal-contract test and Bazel declaration. The MCP service, Scribe and plugin caller contracts passed. |
| Other platform crates and Python packages | Pending | `platform/`, including Vision, Pipeline, Registry, Ontology, Amarth and document compiler clients. |
| Deployable services | Pending | `services/`, including Gateway, Intake, Registry, MCP and Document Compiler. |
| Inference and application models | Pending | `machine-learning/`, including inference, Scribe and Eru. |
| Plugins | Pending | `plugins/`, with an entry per plugin when its review begins. |
| Frontend verification tools | In review | All seven TypeScript files in `front/testing` and their Bazel and TypeScript configuration. Include both frontend consumers and the Chromium collector contract. |
| Dashboard and shared UI | Pending | Runtime, server, Vue components, browser workflows and package boundaries under `front/`. |
| Verification, delivery and remaining tool code | Pending | Proprietary code under `build/`, `infrastructure/`, `tests/`, `database/`, `schemas/`, `typings/` and any remaining tracked paths discovered from Git. |

## Starting evidence

The last [verified workspace collection](https://app.buildbuddy.io/invocation/747842f1-58d0-4c5d-80b2-b6208422a582)
passed 290 Bazel coverage targets and measured 563 functions above CRAP 30,
with 431 applicable functions unmeasured. The initial comparison had 595 and
458 respectively. Subsequent focused fixes are outside this measurement.
The [last workspace Python check](https://app.buildbuddy.io/invocation/719ae185-c377-4c4d-95bc-59fa2e79a2dc)
reported 8,294 strict diagnostics. These counts are starting evidence for the
review and do not establish conformance for any component.

The E2E fixture startup fix `646ef75e3` passed the
[pipeline lifecycle scenario](https://app.buildbuddy.io/invocation/a7e2d0ae-44b5-4de0-9989-f777ddbcf221)
with the strict Bzlmod lock, the
[support test](https://app.buildbuddy.io/invocation/df8cfab1-5737-480c-b2a2-4de4b0d67009),
and [Gazelle](https://app.buildbuddy.io/invocation/49b3234a-4155-4f75-b319-b6ee80344668).
The other five E2E targets passed in two earlier independent runs
([execution and proxy](https://app.buildbuddy.io/invocation/cebca9ab-d317-4db1-8399-758a36779cfa),
[publication, authentication and dashboard](https://app.buildbuddy.io/invocation/5d7d1733-867f-403f-9a86-d43018af6464)).
The full presubmit still needs the Docker and kernel setup required by
`ambient_test`.

## Telemetry review

Review opened at `83796acc3`. Scope comprises all 30 tracked files under
`platform/telemetry`, with one checked-in generated Rust artifact. The Python
and TypeScript contract outputs are checked at their consuming packages.

- The runtime owns the bounded SDK queues and exporter shutdown in binaries.
  Library scopes consume the installed global providers. The
  [Bazel regressions](https://app.buildbuddy.io/invocation/48641f33-ef78-4d3d-8690-efc2eb8fefcd)
  reproduced publication after a rejected subscriber and a panic outside
  Tokio. Startup now checks the runtime and publishes only after registering
  the subscriber. The legacy log bridge reports an occupied logger through
  OTLP. The [Bazel Rustfmt, Clippy and Rustdoc controls](https://app.buildbuddy.io/invocation/a7604d98-1f7a-46de-83c1-5606963cc711)
  passed with the regenerated Bzlmod lock. Cargo formatting and strict Clippy
  passed locally.
- The semantic registry uses stable signal names, bounded operational metric
  labels and a separate protected audit vocabulary. Rust and Vision now emit
  `deployment.environment.name`, the key declared in the schema. Both producer
  regressions [failed on the previous key](https://app.buildbuddy.io/invocation/615ffef4-11a2-4ca6-ab7f-7184be627480).
  The collector default, Loki index and Alloy profile label use the same key
  or its underscore representation. The [nine targeted Bazel tests](https://app.buildbuddy.io/invocation/5181272a-d677-4457-b82f-e2de0b8187e7)
  then passed with `--lockfile_mode=error`, including the Weaver live check,
  Vision telemetry and E2E archive support. Deployed backend queries remain
  part of the observability infrastructure review.
- [Gazelle](https://app.buildbuddy.io/invocation/18bd390d-a075-468c-a28c-9d6fed827827)
  passed with the strict lock and reproduced `gazelle_python.yaml` byte for
  byte.
- Typed YAML and JSON inputs and a protocol-compatible Vision fixture reduced
  the policy and live-check tests from 45 strict BasedPyright errors to zero.
  Ruff passed. Dryer found no candidates at 0.8 similarity across the changed
  Rust runtime and two Python contract tests. Vision's existing test-file type
  diagnostics belong to its separate source review.
- The [targeted Bazel LCOV](https://app.buildbuddy.io/invocation/25bc7c80-670a-45e2-a705-c8f6ba8f983a)
  was verified against its receipt and source fingerprint. The pinned Crapper
  adapter measured all 22 applicable functions below 10. The remaining Rust
  declaration has no body. The earlier canonical collection measured 19
  applicable functions and one CRAP score between 10 and 30.

| Language | Applicable | Sum of CC | Mean function coverage | CRAP < 10 | CRAP 10–30 | CRAP > 30 | Missing |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Rust | 10 | 26 | 74.05% | 10 | 0 | 0 | 0 |
| Python | 12 | 37 | 97.92% | 12 | 0 | 0 | 0 |

## MCP core review

The service owns token verification and public transport. Scribe and plugins
use the core delegation adapter. Gateway authority remains bound to the
registered resource. Reviewed exact OAuth identifiers, the shared JWKS cache,
cancellation, provider result parsing, legal input constraints and mail draft
envelope rules.

- The [Gateway and provider regressions](https://app.buildbuddy.io/invocation/6b573e88-72df-41b1-ae69-077dc63f409f)
  reproduced coerced grant fields and the unhandled provider JSON error. The
  adapter now validates the bearer and expiry before opening the provider
  transport. It converts confirmed results to bounded JSON records and retains
  typed W3C metadata.
- The [JWKS regression](https://app.buildbuddy.io/invocation/85c5685b-6868-457e-9dd0-543ed2c97ae4)
  proved that a cancelled fetch consumed the shared refresh budget. The lock
  now protects reservation rollback so a waiting request can finish. The
  [OAuth URL regressions](https://app.buildbuddy.io/invocation/5f17aec1-4187-4c4a-95ee-b6765df466d6)
  cover parser-normalized whitespace, empty delimiters, user information and
  invalid ports.
- The [legal contract](https://app.buildbuddy.io/invocation/cf4b52e2-b15d-4c77-b963-8a994864f0cc)
  reproduced whitespace-only query leakage. Validation now canonicalizes the
  bounded query and checks each independent corpus filter, date order and
  identifier alternatives.
- [Six Bazel targets](https://app.buildbuddy.io/invocation/38641cac-d2e1-4959-9641-d99fdd886aab)
  passed with `--lockfile_mode=error`. [Gazelle](https://app.buildbuddy.io/invocation/5cf84c23-db13-4bb4-8c86-c3dc1f0f9639)
  regenerated the identical manifest. BasedPyright under the locked MCP 2.3.0
  environment fell from eight diagnostics to zero. Ruff passed and Dryer
  found no candidates at 0.8 similarity in the reviewed Python package.
- The [targeted Bazel LCOV](https://app.buildbuddy.io/invocation/7991f8fd-4ea3-4d87-9b47-de7757704129)
  was verified against its receipt and source fingerprint. The pinned Crapper
  adapter measured all 26 functions below 10, with no missing evidence.
  `DecisionSearch.validate_search` fell from CC 16 and CRAP 91.85 to CC 8 and
  CRAP 8.09. The final test target label was aligned with Gazelle after the
  coverage run. Its Python source and test body are the same.

| Collection | Functions | Sum of CC | Mean function coverage | CRAP < 10 | CRAP 10–30 | CRAP > 30 | Missing |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Workspace reference | 20 | 91 | 61.69% | 13 | 6 | 1 | 0 |
| Targeted MCP | 26 | 94 | 85.20% | 26 | 0 | 0 | 0 |
