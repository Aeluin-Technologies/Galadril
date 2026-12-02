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
| Vision | In review | Actor dispatch, inference loading, process bootstrap and raw object keys are recorded below. Full Vision source and strict typing gates remain open. |
| Other platform crates and Python packages | Pending | Pipeline, Registry, Ontology, Amarth and document compiler clients remain in the review queue. |
| Intake | Closed | The dedicated Intake review below records zero measured blocking CRAP scores and the limits of startup coverage and the release lifecycle run. |
| Other deployable services | Pending | Gateway, Registry, MCP and Document Compiler remain in the review queue. |
| Inference and application models | Pending | `machine-learning/`, including inference, Scribe and Eru. |
| Plugins | Pending | `plugins/`, with an entry per plugin when its review begins. |
| Frontend verification tools | In review | All eleven TypeScript files currently present in `front/testing`, their Bazel and TypeScript configuration, and the `rules_js` coverage patch. Review the Node and Chromium collectors and both frontend consumers. |
| Dashboard and shared UI | Pending | Runtime, server, Vue components, browser workflows and package boundaries under `front/`. |
| Verification, delivery and remaining tool code | Pending | Proprietary code under `build/`, `infrastructure/`, `tests/`, `database/`, `schemas/`, `typings/` and any remaining tracked paths discovered from Git. |

## Continuation from `8574c7554`

The previous checkout at `/private/tmp/galadril-engineering-standard` was
incomplete and had lost its Git link. This checkout reconstructs the committed
branch and includes 17 recovered modified tracked paths and three recovered
TypeScript sources. The original checkout and the primary checkout were not
modified. This record describes the dirty source at that base revision.

| File | Semantic review and disposition |
| --- | --- |
| `front/ui/eslint.config.ts` | Reused the existing arrow policy for shared TypeScript and Vue. The Bazel lint test identified 40 ordinary declarations before migration. |
| `front/ui/src/components/Button.vue` | Retained the pending-state guard, action ownership, error feedback and bounded telemetry. Converted the click handler. |
| `front/ui/src/components/Dialog.vue` | Retained the modal and non-modal paths, focus restoration and lifecycle registration. All handler bindings are initialized before the immediate watcher. |
| `front/ui/src/components/Tooltip.vue` | Retained generation-based stale-result rejection, DOM listener identity and the lifecycle cleanup sequence. The handlers are initialized before the immediate watcher. |
| `front/ui/src/components/Textarea.vue` | Retained the post-render autosize callback and registered it after initialization. |
| `front/ui/src/components/SearchSelect.vue` | Normalize the query once per filter evaluation, use the existing options for a blank query, and add each group to the map once. Keep locale-aware matching across label and description and existing insertion order. |
| `front/ui/src/patterns/FileDrop.vue`, `front/ui/src/file-drag.ts`, `front/ui/tests/file-drag.test.ts` | Retained the boundary between DOM events and nested drag state, and preserved ordinary methods on `FileDragSession`. The existing test exercises nested depth, non-file inputs and reset. |
| `front/ui/src/action-metrics.ts` | Kept the shared UI meter and the host's provider boundary. Converted both exported functions. |
| `front/ui/playground/app/components/DataSources.vue`, `front/ui/playground/app/components/WorkspaceView.vue` | Converted gallery event handlers and kept simulation local to the gallery. |
| `front/ui/tests/check.ts`, `front/ui/tests/playwright.config.ts` | Converted the scoped format traversal and the fixture configuration factory. The recursive binding is called after initialization. |
| `front/testing/coverage-report.ts`, `front/BUILD.bazel` | Retained the shared LCOV writer. Node and Chromium both need the same branch identity, and Node now avoids importing the browser collector. |
| `platform/registry/python/galadril_registry_api/client.py`, `platform/registry/python/tests/test_client.py` | Retained verified HTTPS transport and the published revision contract used by Vision bootstrap and pinned runtime loading. Reviewed the existing transport and revision regressions. |
| `services/intake/src/application/mod.rs`, `services/intake/src/domain/ports.rs` | Retained the required opaque admission on the trusted raw-ingestion path and the negative cases for missing and malformed handles. |

- Eight recovered targets passed locally with `--nocache_test_results` and
  `--lockfile_mode=error`: four frontend tooling targets, the Registry client,
  two Vision tests and the Intake test.
- Shared UI format, lint, type checking and drag state passed. The dashboard's
  existing lint scope passed as a consuming package. All 20 shared UI Chromium
  scenarios passed after supplying the macOS browser cache and Bazel's
  Playwright module path, and disabling the Node filesystem patch for that
  invocation. The temporary adjustment to the browser launcher configuration
  was reverted.
- The Intake characterization test passed before the refactor and after it,
  covering a normalized key with leading slashes and exact key equality.
  The production and test targets pass the Bazel engineering Rust aspects.
  Compare borrowed key slices and scan each admission character at most once.
- Workspace Ruff lint and format passed. Local stable Rustfmt still reports
  differences in 180 files, and the repository's nightly formatting options
  are unavailable to that run. The workspace Bazel invocation stopped at the
  missing C++ toolchain for `//build/document_compiler:native` on macOS, with
  14 passing tests, one failed browser launch and 208 tests without verdicts.
  The targeted Chromium pass above used the adapted macOS environment.

Local diagnostics also passed workspace Clippy with all targets and features.
BuildBuddy is the required validation environment. After explicit transfer
authorization, the checkpoint was submitted to BuildBuddy. See the remote
results below. The interrupted local coverage run produced no CRAP score.

The records above cover the changed shared UI functions and named related
files. The remaining shared UI files and the dashboard convention migration
are still pending. No new workspace CRAP measurement was taken.

## Dashboard shared utilities

Reviewed all files in `front/dashboard/shared`. The two modules are used by
both the Nuxt application and server.

| File | Semantic review and disposition |
| --- | --- |
| `front/dashboard/shared/records.ts` | Keep decoded JSON as `unknown` until the envelope is checked. Keep optional fallbacks and required string validation distinct for authentication, replay and other consumers. Converted the five functions to arrow bindings. |
| `front/dashboard/shared/text.ts` | Keep a single pass through the string and preserve the original value when an archive filename needs no substitutions. Keep DEL handling explicit because protocol fields and archive entry sanitization have different contracts. Converted both functions. |
| `front/dashboard/eslint.config.ts`, `front/dashboard/tsconfig.dashboard.json` | Apply the shared ESLint arrow policy to the shared directory and explicitly include all shared sources in application type checking. |
| `front/dashboard/tests/check-ui.ts` | Require the existing intentionally invalid fixture to trigger `func-style` as well as the existing strict typing and format checks. Place it in the ESLint scope exercised by the regression. |

BuildBuddy checks for the combined checkpoint were submitted on 2026-12-02
from the isolated branch diff with the strict Bzlmod lock:
[frontend](https://app.buildbuddy.io/invocation/40cb6127-3414-4bf6-8897-14b73384b598),
[backend](https://app.buildbuddy.io/invocation/1f66e922-fff0-49ce-9364-4781801f722f)
and [workspace](https://app.buildbuddy.io/invocation/dadc189f-d4df-4514-a320-6a0ba0cbf198).
The backend invocation ran all five targets successfully without reusing test
results. Registry client, Vision startup and pipeline storage, Intake and the
plugin architecture boundary passed. Its Intake engineering build passed.
The workspace invocation had already reported failures for
`//infrastructure/docker/tests:collectors_test` and
`//infrastructure/kubernetes:ambient_test` at this checkpoint.

The frontend invocation ran all 14 targets without reusing test results.
The shared UI Chromium target and dashboard lint, format, policy, type check
and native resolver passed. Four runtime consumers passed in a separate
[uninstrumented run](https://app.buildbuddy.io/invocation/68aec56b-f111-4978-ba57-6ccb2a9ab2e4).
Their instrumented execution failed with Node module resolution errors, so
this checkpoint has no new dashboard CRAP score. The separate replay with the
arrow rule disabled was blocked before dispatch by automatic review.

Application components, server adapters and the other dashboard utilities
remain in the review queue.

## Document Compiler archive contract

Reviewed `platform/document-compiler/src/archive.rs`,
`platform/document-compiler/tests/archive.rs`, the shared path validator in
`src/domain.rs`, and the two Gateway export callers in
`services/gateway/src/application/usecases/pengolo/compiler.rs`. The archive
writer owns its output and enforces a size budget before writing each entry.
Path and duplicate rejection occur before the writer is mutated.

Renamed the old regression to describe its actual traversal and duplicate
checks. The new test verifies that empty archives and a 65th entry are rejected
and that the admitted entries are still readable after that rejection.
The [BuildBuddy archive test](https://app.buildbuddy.io/invocation/b04f15ed-122a-4ecb-aba6-4c8ee6e741bf) passed without reusing the test result.
The full compiler client and service remain in the review queue.

The targeted coverage run exercises Intake and four dashboard consumer targets:
[BuildBuddy coverage and CRAP](https://app.buildbuddy.io/invocation/e4566288-aa6c-4736-a26d-10708c13e861).
The dashboard tests failed under instrumentation. The isolated
[Intake coverage run](https://app.buildbuddy.io/invocation/3ae6adf5-9119-46e5-99f2-2813297c81fb)
passed the test and produced LCOV, an attestation receipt and a Crapper
report. The runner lacked `jq` for the final summary. The retrieved
artifacts matched their BuildBuddy digests and the receipt's LCOV digest.
`AuthzHints::require_trusted_ingestion` scored 15.0 at CC 15 with 100% mapped
line coverage. The checks form one admission contract and are kept together.
BuildBuddy [Rustfmt and Clippy](https://app.buildbuddy.io/invocation/547b75f0-324d-42bb-a862-53c276f97906)
passed for both Intake targets.

## Vision dedicated conformance review

The queue covers `platform/vision` source, owned tests and build files.
Follow load and dispatch into the inference runtime through its public API.
Keep Registry publication, ontology authority, and tenant-scoped persistence
at their owning boundaries.

| File | Review and disposition |
| --- | --- |
| `src/galadril_vision/adapters/inference.py` | Reuse the immutable model and storage cache key for initialization instead of independently passing the same seven coordinates. Retain the shared load, eviction after failure, and shielding of native predictions until completion. |
| `tests/actors/test_actor_inference.py`, `tests/actors/BUILD.bazel` | Use typed model keys in the fake loaders. Keep tests for two simultaneous callers, cancellation, retry and isolation between storage origins. |
| `src/galadril_vision/actors/dispatcher.py`, `tests/streaming/test_ray_dispatch.py` | Treat awaitable output as unknown until its binary wire type has been checked. Valid JSON text previously bypassed the actor's explicit binary contract. Classify that case as an invalid result. Existing streaming validation still owns command and tenant identity matching. |
| `src/galadril_vision/actors/worker.py`, `actors/__init__.py`, `actors/BUILD.bazel` | Reviewed actor serialization, W3C propagation and resource-class metrics. The actor already serializes results to bytes. |
| `src/galadril_vision/compute/loader.py`, `tests/compute/loader.py` and their Bazel declarations | Removed the reflective loader and tests of that isolated implementation after finding no runtime or external consumers. The production actor uses InferenceEngine through the inference adapter. |
| `src/galadril_vision/main.py`, `tests/test_main.py` | Join the running consumer task even when broker shutdown fails. Relinquish ownership before stopping on reload to avoid a second stop. Close Registry after stopping the consumer and preserve the original error or cancellation. Type the argument parser namespace. Initialize observability and cloud settings once for the pinned deployment, preserving its selection and initialization order. |
| `src/galadril_vision/common/pipelines.py`, `tests/test_pipeline_storage.py` | Attempt to close the Registry channel after successful, unavailable, failed and cancelled lookups. Preserve the original outcome if cleanup also fails. Retain the tenant identity checks, pinned revision comparison, bounded retry backoff and connector ownership. |
| `src/galadril_vision/common/config.py`, `tests/test_config.py` | Apply the same Pydantic validators to environment defaults and explicit fields for the operator GOL origin and workload credential path. Keep published pipeline documents separate from trusted settings. Follow-up review covers connector immutability and eliminating repeated conversions across the pipeline configuration boundary. |
| `src/galadril_vision/common/schemas.py`, `tests/kafka/test_schemas_validator.py` | Delegate tenant validation once to the ontology-owned normalizer. Preserve source, provenance and payload schemas. Timestamp fallback behavior needs a review against normalize, replay and producer contracts. |
| `src/galadril_vision/common/{__init__,eskg,exceptions,types}.py`, `tests/test_types.py` | Inspected the shared exports, Ray exception serialization, structural relation rules and embedding key normalization. Preserve existing persistence keys until compatibility with stored embeddings and every re-normalizing caller has been established. |
| `src/galadril_vision/streaming/app.py`, `tests/streaming/test_faststream_app.py` | Cancel the unused readiness future and join the outbox worker while preserving the startup outcome. Shut down a newly initialized Ray runtime when readiness probes fail. Keep the existing Ray runtime owner and consumer acknowledgement policy. |
| `src/galadril_vision/streaming/{codec,security,topics}.py` | Inspected binary Avro framing, duplicate-header rejection, lazy decoder ownership, topic assignment, and the GOL release and handoff contract. Keep tenant, revision and historical authorization checks. The JSON normalization round trip remains a performance review item. |
| `src/galadril_vision/streaming/handlers.py::_require_result_scope`, `tests/streaming/test_streaming_handlers.py` | Cover denied replay from the execution ledger when tenant, revision or admission differs. Verify that neither actor execution nor broker publication occurs. |
| `src/galadril_vision/causal/runner.py::_relationship_timestamp`, `tests/causal/test_runner.py` | Use a single exhaustive dispatch on the timestamp representation. Exercise observed-at fallback, aware and naive timestamps, the bounded window, invalid input and missing data through the native observation contract. |
| `src/galadril_vision/causal/runner.py`, `causal/BUILD.bazel`, `src/galadril_vision/adapters/builtin.py`, `tests/causal/test_runner.py` | Read causal slice settings from the existing parameter mapping. Preserve numerical bounds and legacy defaults. Retire the unused SQL metric model and the namespace conversion. Type the verified cache projection at its database boundary. Cover unsupported and empty slices without starting native analysis. |
| `src/galadril_vision/compute/tasks.py::resolve_entities_batch` | Use the typed candidate lookup implemented by the actor-local PostgreSQL store. Drop the reflective choice between vector methods and the obsolete compatibility record. Preserve tenant scoping, timeout classification and the disabled-resolver behavior. |
| `tests/coverage_gate.py`, `tests/test_coverage_gate.py` | Remove the obsolete loader test from the explicit compute path list. Preserve the 80% threshold and exclusion of Docker integration tests from this harness. |
| `src/galadril_vision/runtime.py`, `tests/test_runtime.py` | Attempt to close the provisional PostgreSQL client and preserve the original provisioning error or cancellation if ordinary cleanup also fails. Send only the cleanup exception type to structured logs. Preserve normal return and close failure behavior when provisioning succeeds. |
| `src/galadril_vision/compute/helpers.py::is_tenant_raw_key`, `tests/compute/helpers.py` | Validate the exact object storage key with explicit tenant and raw boundaries. Reject empty path segments without normalizing the key before comparison. The rest of the compute mapping helpers remain in review. |

BuildBuddy reproduced the wrong Ray wire type, both masked PostgreSQL outcomes
and all four malformed raw-key layouts before changes.
[Ray regression](https://app.buildbuddy.io/invocation/1faeee96-6551-4640-a562-cf7a6647f8e3)
· [PostgreSQL regressions](https://app.buildbuddy.io/invocation/14759a2c-af54-46a8-bb50-389872c259c3)
· [Raw-key regressions](https://app.buildbuddy.io/invocation/61881a2d-237e-4ac1-b61d-64e166e8c1c6).

The consumer shutdown regressions failed on the original code during both
reload and cancellation. The corrected checkpoint passed ten test targets
and the architecture gate.
[Shutdown regressions](https://app.buildbuddy.io/invocation/cd7e5981-f761-42a1-b48a-68091ac200b7)
· [Supervision, targeted tests and architecture](https://app.buildbuddy.io/invocation/55ee80dc-df90-4f62-9834-12e0509bcb8e).

The Registry channel regressions reproduced masked retry and cancellation
outcomes. The corrected batch passed both test targets. An additional
startup regression reproduced duplicate initialization for pinned
deployments. The subsequent checkpoint passed ten test targets and the
architecture gate.
[Registry red](https://app.buildbuddy.io/invocation/c74ee1a4-149b-4eed-857d-000f9d431d74)
· [Registry green](https://app.buildbuddy.io/invocation/bcbfe9be-24b4-48f3-b009-9f938ce3fdfa)
· [Pinned startup red](https://app.buildbuddy.io/invocation/c25bbb10-ac43-4dcf-a634-a2faa0bc5fa4)
· [Pinned startup green](https://app.buildbuddy.io/invocation/ffd1398f-d50e-4a6f-a477-4eb1f8eff7f3).

The GOL defaults regressions reproduced acceptance of a relative worker key
path and an invalid Gateway origin from environment defaults. Configuration,
pipeline storage and startup tests passed after validation was enabled.
[Configuration red](https://app.buildbuddy.io/invocation/cbef84db-40d6-46e2-bca7-ff03dfda623c)
· [Configuration green](https://app.buildbuddy.io/invocation/4b94caa9-6dd5-4db2-a48f-ff9ee3555862).

BuildBuddy reproduced cancellation being replaced by outbox cleanup failure
and missing Ray shutdown after a failed readiness probe.
[Outbox red](https://app.buildbuddy.io/invocation/2ce204ba-6313-487e-ba51-ca671d66e8b8)
· [Outbox green](https://app.buildbuddy.io/invocation/02ef4ecb-b2cb-4f44-853e-2f16027923f0)
· [Ray ownership red](https://app.buildbuddy.io/invocation/b97a09fb-4d70-4610-b42a-9f5f41e24f91)
· [Ray ownership replay](https://app.buildbuddy.io/invocation/f0826c60-366c-4a80-b30b-0e236f8228cd).

The model retirement batch passed all five applicable tests and regenerated
an identical Python manifest. Gazelle's Vision diff remains nonempty across
source packages and test declarations beyond the two removed loader entries.
[BuildBuddy model and Gazelle batch](https://app.buildbuddy.io/invocation/305831c4-d2fe-46dd-b6ca-0f2d93af3122).

| Targeted function | Before CRAP | After CRAP | Mapped coverage after |
| --- | ---: | ---: | ---: |
| `RayActorDispatcher.dispatch` | 22.61 | 16.38 | 55.0% |
| `get_inference_engine` | 3.00 | 3.00 | 100% |
| `_load_inference_engine` | 1.00 | 1.00 | 100% |
| `prepare_database` | 1.00 | 3.01 | 90.91% |

Both bounded collections used the same three test targets and have matching
LCOV and receipt digests. The additional cleanup branch increases complexity
and now preserves the primary outcome. Dispatch still owns submission,
timing, result validation and error classification within one span. The
smaller coverage scope does not exercise native prediction. An expanded run
includes the actor processor's cancellation regression and raw-key helpers.
[Targeted before](https://app.buildbuddy.io/invocation/4e2b1905-156d-4c97-aef3-73aa54c46caa)
· [Targeted after](https://app.buildbuddy.io/invocation/17a35398-ed10-4baf-832a-aa7c53ade555)
· [Expanded coverage](https://app.buildbuddy.io/invocation/c89ee229-2b72-4fff-916d-f980717206e9).

The expanded collection measures `is_tenant_raw_key` at CRAP 7.00 with 100%
coverage and `predict_with_admission` at CRAP 12.41 with 33.33% coverage.
The prediction function keeps admission, timing and native-task draining
together. The scoped collection exercises cancellation. Admission and
ordinary completion still need coverage in the broader inference review.

| Publication function | Before CRAP | After CRAP | Mapped coverage after |
| --- | ---: | ---: | ---: |
| `serve_publications` | 35.39 | 24.94 | 72.22% |
| `_stop_publication` | — | 1.00 | 100% |
| `load_published_pipeline` | 22.62 | 23.33 | 66.67% |
| `for_ingress_identity` | 10.50 | 10.50 | 50.00% |
| `main` | 13.45 | 13.45 | 72.73% |

The publication harness used seven test targets in both collections.
Supervision owns discovery, revision transitions and task completion.
Registry lookup keeps the pinned-revision, discovery and error
classification paths together. The cleanup regression initially raised
its score to 30.94. A contract test for unexpected transport errors
exercises exception translation and causal chaining, bringing it to 23.33.
The ingress lookup keeps tenant, revision and source checks together.
The entry point retains explicit modes for local use, discovery, pinned
deployment and database preparation. The workspace CRAP gate still fails
when run with this partial measurement.
[Publication coverage before](https://app.buildbuddy.io/invocation/f9d967e9-de01-49d0-bfb8-24abf45c7495)
· [Publication coverage after](https://app.buildbuddy.io/invocation/b7ffc6b6-3ca7-4dbe-942c-c307ad79c801).

The strict Python reference reported 1,327 diagnostic entries under Vision.
The workspace gate reported 8,223 errors overall and one format violation
under `third_party/hipporag`. Vision diagnostics include untyped logging and
third-party values, test access to private interfaces, and actual argument
and data type mismatches. Typing the CLI parser and loggers, clarifying
the public artifact conversion boundary and using typed mocks brought
the measured count to 1,286 before the FastStream tests and 1,287 after
the outbox regression. Strict typing remains open.
[BuildBuddy strict Python reference](https://app.buildbuddy.io/invocation/abf45a78-a8b4-4238-94d1-1304691dca08).

The first Vision checkpoint does not verify the full component. Remaining
queues include Registry-backed publication and configuration, FastStream
lifecycle, the remaining adapter and compute files, PostgreSQL and S3
connectors, ontology and ESKG persistence, identity and causal computation,
telemetry, and the corresponding tests and build definitions.
[Latest targeted tests and architecture](https://app.buildbuddy.io/invocation/58e0240a-19d2-4217-9ffe-d3f22ea451cb)
· [Strict Python reference](https://app.buildbuddy.io/invocation/abf45a78-a8b4-4238-94d1-1304691dca08).


Additional BuildBuddy checks cover the typed logging boundary and the
public artifact conversion entry point. The component and
consumer test run passed 41 of 42 targets. PostgreSQL ESKG, Kafka security,
SpiceDB, Gateway and Intake passed. The coverage target failed during
collection because it still referenced the retired loader test. The
reference was removed. Its replay passed at 83.37% with the required
80% threshold unchanged.
[Vision boundary tests](https://app.buildbuddy.io/invocation/ae150c3b-9be8-46a8-a3d5-aaa77cfed69c)
· [Python quality follow-up](https://app.buildbuddy.io/invocation/50b48148-e075-4b7a-8b6c-4b1feef8b848)
· [Earlier Python diagnostic comparison](https://app.buildbuddy.io/invocation/da548491-a0ea-4147-b9de-3595a21402f3)
· [Broader Vision and integration suite](https://app.buildbuddy.io/invocation/e555b793-c428-42a1-afbc-cb0454a566ce)
· [Coverage target replay](https://app.buildbuddy.io/invocation/11c8a9f3-e44f-4d9e-b3dd-f7a863584919)
· [Outbox quality replay](https://app.buildbuddy.io/invocation/5d772424-22ea-4483-a422-58d6972a086c).
The full Vision unit coverage milestone uses 34 targeted test labels with
identical selection before and after the batch. The attested artifacts cover
all applicable functions discovered by Crapper in Vision source files.

| Component CRAP evidence | Before | After |
| --- | ---: | ---: |
| Below 10 | 344 | 345 |
| From 10 through 30 | 64 | 64 |
| Above 30, blocking | 23 | 21 |
| Applicable functions with missing coverage mapping | 0 | 0 |
| Mapped functions with zero hits | 25 | 23 |
| Nonapplicable declarations | 40 | 39 |

The slowest areas of remediation remain causal window orchestration,
resolution and sink tasks, and persistence and inference adapters. No
full-component CRAP pass is claimed.
[Vision component CRAP before](https://app.buildbuddy.io/invocation/d74ef99e-5bd6-4c82-be4e-d1974fa8763c)
· [Vision component CRAP after](https://app.buildbuddy.io/invocation/baf040a8-53c5-4c9b-9b05-f82068f19b9e)
· [Ruff and strict typing checkpoint](https://app.buildbuddy.io/invocation/7a5ee8e4-253a-45ef-91f7-484a8d8b237c)
· [Ray options and startup](https://app.buildbuddy.io/invocation/c7e4f631-4228-4717-9be3-a600063eb518)
· [Ray options Ruff and strict typing](https://app.buildbuddy.io/invocation/0c970ee7-94b8-46ee-8b6d-7073cfa077d4)
· [Replay scope tests](https://app.buildbuddy.io/invocation/2cb7739c-0d90-4ebc-93f7-450c77dc2c0e)
· [Replay scope coverage](https://app.buildbuddy.io/invocation/334adc16-8469-46af-beb1-22b6709eb1d5)
· [Causal timing coverage](https://app.buildbuddy.io/invocation/bcea046a-0ed8-4d2f-86a5-6a53fe8824c3).


The causal slice constructor regression failed with a mapping before the
change. The corrected constructor and actor and application consumers
passed on BuildBuddy. The focused measurement puts the constructor at
CRAP 8.00 with 100% mapped coverage, down from 182.00 with zero hits at
the component checkpoint. Tests cover defaults, custom bounds and
malformed inputs. The unused version-one SQL metric declarations no
longer produce runtime state. Existing pipeline configurations remain accepted.

The causal runner's skip paths and native analysis outcomes now have
direct contract tests. Its CRAP score decreased from 272.00 with zero
hits to 28.80 with 63.16% mapped coverage. The orchestration keeps the
admitted window, native calculation, and durable result together.
Edge persistence and broader graph-window behavior remain in review.
BasedPyright still fails, with 1,249 Vision diagnostics at the causal
production checkpoint. Ruff reported no Vision findings at that checkpoint.

[Causal configuration red](https://app.buildbuddy.io/invocation/ab0f2bc9-76e9-4655-8ddc-e48f5c6e61e4)
· [Causal configuration and consumers](https://app.buildbuddy.io/invocation/5f63095e-3f56-409c-b88f-edf3e99659ec)
· [Causal evidence and consumers](https://app.buildbuddy.io/invocation/e220c8e0-86b0-4c02-8160-ccb0a6e82433)
· [Limits and skip paths](https://app.buildbuddy.io/invocation/eb91c81c-78d9-48b7-958d-3836e7f258ca)
· [Native outcomes and CRAP](https://app.buildbuddy.io/invocation/dd9cac4c-b791-4020-9851-a76074f28240)
· [Vision targeted tests and architecture](https://app.buildbuddy.io/invocation/193b1ad9-2bb7-4cb6-a335-a99499f0a135)
· [Causal Python quality](https://app.buildbuddy.io/invocation/fc60af8b-9fb6-4278-96ab-3e930c99ed7b)
· [Native outcome test quality](https://app.buildbuddy.io/invocation/93906eed-c986-4cd0-bd5a-1bbdb3333e20)
· [Typed candidate dispatch checkpoint](https://app.buildbuddy.io/invocation/f93270f8-3150-417f-a0d1-3c588646e9a6)
· [Final causal regression replay](https://app.buildbuddy.io/invocation/097b9792-fbf2-4fbd-be58-52e04f52c860)
· [Final Python quality replay](https://app.buildbuddy.io/invocation/4b2b8eef-11e5-4e31-bed1-67af97755cf8).


### Vision structural typing corrections

| Boundary | Review and disposition |
| --- | --- |
| `causal/runner.py` and causal tests | Project the in-process Amarth result into typed links, effect estimates and analysis metadata. Preserve the native link and effect sequences without tuple copies. Carry the PostgreSQL projection types from the SELECT boundary to analysis and leave signed-state JSON opaque until admission. The persistence test checks tenant, endpoints and treatment effect, and verifies a native failure writes no link. |
| `common/pipelines.py` and publication tests | Reject malformed JSON and non-object Registry artifacts as publication errors. Reuse the JSON decoder's string-key guarantee with one typed conversion. |
| `common/config.py` and YAML configuration tests | Validate top-level key types once when reading a service or pipeline file. Reject numeric pipeline keys before merging declarations into trusted connector settings. |
| `compute/helpers.py`, its tests and the persistence caller | Carry document source and checksum as an explicit record through evidence validation. Remove the unused parameter reflection helper and its isolated test. |
| `actors/dispatcher.py` | Narrow the Ray exception cause at the dispatcher boundary before reading a domain processing error. Document the error and cancellation contract. |
| `tests/postgres/test_graph.py` | Model query results and connection methods once in typed doubles. Use the actual connector configuration and Python's asynchronous null context for transaction fixtures. |

The strict report after the PostgreSQL fixture change measured 1,147
Vision diagnostics from the 1,249 baseline. Production diagnostics fell
from 339 to 290. The graph tests fell from 177 to 126, the causal runner
from 27 to 4, and the Registry JSON boundary from 4 to 0 at this checkpoint.
The causal orchestration score decreased from 28.80 to 17.93 with 76.47%
mapped coverage. Its remaining branches include cache
reuse and additional graph evidence paths. The current record concerns
this lot, and component-wide typing and CRAP remain open.

[Registry regression before](https://app.buildbuddy.io/invocation/9af2b0c7-af5e-49b1-92c8-ab7ad0907469)
· [Registry after](https://app.buildbuddy.io/invocation/80e74cb6-adec-4080-9528-aca5948d0782)
· [Causal persistence and CRAP](https://app.buildbuddy.io/invocation/50297a38-248e-499d-ac5b-942ececb2c5d)
· [Evidence and architecture](https://app.buildbuddy.io/invocation/b26412f6-2303-434b-b5cd-cc8381785251)
· [Ray](https://app.buildbuddy.io/invocation/a899d8c4-24ef-4ec4-be60-233226fa5de9)
· [PostgreSQL](https://app.buildbuddy.io/invocation/aa22536a-990d-4dd1-9bd3-ba2b0e91cdf2)
· [Intermediate strict report](https://app.buildbuddy.io/invocation/8edd298a-3b3c-4179-8bcd-d676ff78ba17)
· [Strict report after the PostgreSQL fixture change](https://app.buildbuddy.io/invocation/28bd9426-c727-4221-aef1-6b566976f463)
· [YAML regression before](https://app.buildbuddy.io/invocation/34d5850c-de7a-43c9-9be3-d4e0d39a0128)
· [YAML and startup after](https://app.buildbuddy.io/invocation/4adb17c1-1c29-406d-a4b3-bb12ca3f3379)
· [Latest strict report](https://app.buildbuddy.io/invocation/f649a2cc-2db2-411e-aabb-6561f82bfc56).

The subsequent Vision report counted 1,139 diagnostics. Ruff identified a
single Vision formatting difference in the causal vector conversion,
which was corrected in the next batch.
[Strict report](https://app.buildbuddy.io/invocation/f649a2cc-2db2-411e-aabb-6561f82bfc56).

The memory adapter now builds the typed three-field fact projection once
and reuses it for the signed GOL proposal and the PostgreSQL facts column.
It uses the declared GOL transport alias and a typed logger. The memory and actor tests passed, including a nonempty fact list that
must match in the signed proposal and persisted facts column.
[Initial memory and actor tests](https://app.buildbuddy.io/invocation/8e3385da-04f3-4b01-833f-7398a74b74d9)
· [Signed and persisted fact contract](https://app.buildbuddy.io/invocation/cc98ce03-aa3e-46fc-887c-2314591a221f)
· [Memory Python checkpoint](https://app.buildbuddy.io/invocation/43ba182d-d7aa-445a-afa0-90429ef78ce0).

The actor's raw inference input now declares its decoded content,
modality, MIME type and source context at the producer boundary. The
consumer reads required fields directly. The representation remains a
dictionary and no extra serialization or validation pass was added.
[Raw inference input and architecture](https://app.buildbuddy.io/invocation/5b18e0b8-6b99-4152-9e5e-0d0203cce0c7)
· [Memory coverage](https://app.buildbuddy.io/invocation/f0786473-e3b0-4618-a75a-984d95f142ed).

#### Typed routing, GOL, publication and evidence contracts

The GOL lot measured 1,106 Vision diagnostics, down from 1,139 in the
previous report and 1,249 in the baseline. Ruff reported no Vision
formatting differences in this checkpoint. The validation of published
selector arrays now shares one typed path. GOL requests use their
declared transport names in actor execution and Kafka. The CRAP for
`ontology_contract` improved from 49.50 to 14.55. The intermediate score
reflects the rejection branches for invalid selectors and unsupported
kinds before binding the calculation.

The raw inference contract uses existing typed dictionary guards for
source data and state projections. Its cancellation test now exercises
real inline input preparation. The original fixture bypassed that
boundary and supplied an incomplete envelope.
[Inference and architecture](https://app.buildbuddy.io/invocation/9eb832c9-c92f-477e-be8e-5c2792b4534e)
· [GOL and architecture](https://app.buildbuddy.io/invocation/4c603740-5ad1-4ba6-a993-19a271d84680)
· [GOL coverage](https://app.buildbuddy.io/invocation/f35dfc4a-50b7-4278-b6cf-5b1dc8c4c6b0)
· [GOL strict report](https://app.buildbuddy.io/invocation/ee7e593f-a291-4e3e-be41-3810711e010e).

Memory indexing verifies the write target before service I/O. Extraction
returns a complete, correlated feature set within its transfer permit
before the persistence phase acquires its write permit. Tests cover a
missing or foreign lease, a missing target, receipt or revision, and an
unscoped timestamp. The final targeted run measured
extraction at 5.76 and indexing at 27.72 with 73.17% mapped coverage,
down from 55.43 in the earlier memory checkpoint. The remaining indexing
branches cover transaction and receipt outcomes.
[Missing target before](https://app.buildbuddy.io/invocation/abc80372-9c1b-4122-b74b-388526a9ac9e)
· [Memory admission and receipts](https://app.buildbuddy.io/invocation/9a5ca914-56fc-4baf-8cad-fbd0a37406ac)
· [Memory tenant isolation and CRAP](https://app.buildbuddy.io/invocation/ad453e85-89fd-465c-8a76-bd02d6a2fbbc).

The process broker exposes the confirmed JSON subset to handlers, timers
and the outbox. The only representation cast lives at composition and
bridges FastStream's invariant recursive dict type. The handlers retain
the same broker, headers and confirmation semantics.
[Kafka, outbox, runtime and architecture](https://app.buildbuddy.io/invocation/e765e1d0-7d5e-4f99-b21f-9166732b61d1)
· [Current strict report](https://app.buildbuddy.io/invocation/fca27398-32d5-4458-a5b4-d3d7a2e15de3).

The subsequent strict report measured 1,086 Vision diagnostics. Its
two Vision formatting differences were applied. The shared compute APIs
now expose their actual module boundaries to the resolution and
persistence callers, and preserve typed JSON scalars in ESKG state values.
[BasedPyright, 1,086 diagnostics](https://app.buildbuddy.io/invocation/fca27398-32d5-4458-a5b4-d3d7a2e15de3)
· [Compute and architecture](https://app.buildbuddy.io/invocation/ba163fbc-4dc5-4c10-a62a-5bf2d89c51ed).

The authorization outbox now models the SQL projection in the exact
RETURNING order. JSON remains untrusted until the existing tuple shape
and tenant scope checks pass. The retry delay uses bounded integer
arithmetic. The flusher tests exercise text, bytes, bytearray and
memoryview inputs and both ends of the retry range.
[Outbox and Kafka](https://app.buildbuddy.io/invocation/b0f70985-84f4-408d-bd4f-879bdfefff05)
· [Outbox tests and coverage](https://app.buildbuddy.io/invocation/e17e04cd-cda4-43f2-a3a7-80e6f5eed324)
· [Strict replay](https://app.buildbuddy.io/invocation/335f6cc6-b3c6-42c4-9da4-4dbee67a9c1c).

#### Streaming, outbox, and aligned compute inputs

The outbox strict checkpoint completed with 1,039 Vision diagnostics.
Two compute import formatting findings from that run were corrected.
The targeted outbox collection measured `_parse_tuples` at 25.58 and
`run_forever` at 24.43. Remaining intermediate paths include invalid
payload shapes and resilient worker error handling.
[Outbox strict checkpoint](https://app.buildbuddy.io/invocation/335f6cc6-b3c6-42c4-9da4-4dbee67a9c1c)
· [Outbox coverage](https://app.buildbuddy.io/invocation/e17e04cd-cda4-43f2-a3a7-80e6f5eed324).

The streaming decoder has one typed boundary for Confluent's asynchronous
constructor decorator. Ray startup consumes a typed projection of the
driver API while retaining the existing readiness and shutdown behavior.
The timer now has an execution test for due commands and lineage with
or without permission. The timer loop improved from CRAP 42.00 to 6.17
with 83.33% mapped coverage. Its publish phase measured 5.02. The fake
occurrence source leaves the cron iterator's own branch coverage open.
[Avro and Ray](https://app.buildbuddy.io/invocation/74495583-ed64-4b01-9f65-2b263e29f018)
· [Streaming and architecture](https://app.buildbuddy.io/invocation/673c0c91-5ffb-4b03-9bf1-aafd4b52ddc7)
· [Timer coverage](https://app.buildbuddy.io/invocation/194e05cd-6b5a-45f8-8eb5-290b45ae0f56).

The sink groups its record identity fields and admitted observation fields
in strict typed iterators. Resolution keeps typed empty records and avoids
an empty prediction allocation. Configured native identity resolution
always takes the transactional candidate confirmation path. The legacy
fallback stays confined to the explicitly disabled resolver mode.
[Compute and architecture](https://app.buildbuddy.io/invocation/b0e460be-126c-49c4-b4aa-9de542ffc8c9)
· [Streaming and compute strict replay](https://app.buildbuddy.io/invocation/11012dba-e38b-4b02-bae2-9f5d31dddcd7).

The completed streaming and compute strict replay measured **943** Vision
diagnostics. Its compute iterator and timer test formatting deltas were
corrected. The sink now rejects misaligned timestamps and spatial fields
before admitting any write. The two regression cases failed on BuildBuddy
before the change and passed afterward. Targeted coverage still scores
`resolve_entities_batch` at 214.46 and `sink_to_db_batch` at 194.21. Both
remain blocking despite the typing and validation improvements.
[Strict checkpoint](https://app.buildbuddy.io/invocation/11012dba-e38b-4b02-bae2-9f5d31dddcd7)
· [Misalignment before](https://app.buildbuddy.io/invocation/d98d0e98-0712-450a-a547-22e7259f7791)
· [Compute regressions and coverage](https://app.buildbuddy.io/invocation/2064d7ea-908a-4bd4-b464-e69d4d6fa534).

The SpiceDB writer now constructs the same TLS and bearer credentials with
gRPC's typed primitives. The writer tests use the real configuration model
and scope their mocks to the gRPC calls. The Kafka normalizer narrows
authorization metadata and geometry at their wire boundaries. Invalid
relationship types produce a validation error before materialization.
[Authorization and architecture](https://app.buildbuddy.io/invocation/5c55fcec-cdec-46d6-8b1d-aa22cce5723b)
· [SpiceDB integration](https://app.buildbuddy.io/invocation/a3571555-2612-479d-8bf5-713ddc6b2e9c)
· [Kafka input and consumer tests](https://app.buildbuddy.io/invocation/a8a68289-7965-4896-b810-ebbfaa3b44d6)
· [Kafka and authorization strict checkpoint](https://app.buildbuddy.io/invocation/769e4912-2d1c-4d4f-bc9b-6f14748a417d).

#### PostgreSQL graph, vector and SQL metadata

The Kafka and authorization checkpoint measured **912** strict diagnostics
(67 production, 845 tests). Explicit types for PostgreSQL and AGE projections
then brought the count to **877** (32 production, 845 tests), with all 23
production diagnostics in `graph.py` and 12 of 14 in `vector.py` resolved.
Graph reads retain the existing fallback for malformed AGE properties and
preserve tenant scoping. Cypher tokens accepted as executable identifiers
remain restricted to the identifier alphabet; SQL limits use integer
literals. Vector similarity uses the order and types of the SQL projection
directly. The prototype read retains the provenance checks before GOL
authorization. The two remaining vector diagnostics concern codec registration
on the connection.
[Strict projection report](https://app.buildbuddy.io/invocation/f37cc7b7-b39a-402f-8b25-438ce29be70f)
· [PostgreSQL contracts](https://app.buildbuddy.io/invocation/d0711b07-89d4-4e71-8b98-6682817bbc90).

The follow-up review covered `connectors/postgres/{graph,vector,models}.py`,
`tests/postgres/{test_graph,test_vector}.py` and the PostgreSQL test target.
The declarative models specify the supported SQLAlchemy metadata objects in
one place. Vector tests configure the executed cursor explicitly. The new
graph tests exercise state projection and provenance conflicts as well as AGE
property decoding.
[Vector and graph contract replay](https://app.buildbuddy.io/invocation/f4cc0047-1dfb-4390-9ad6-9c6ffdb3f6b1)
· [SQL metadata and graph coverage](https://app.buildbuddy.io/invocation/145b4864-3bd1-44a6-9eab-8b5a541fbd50)
· [Graph regression strict checkpoint](https://app.buildbuddy.io/invocation/9bb043d3-0006-4333-86fd-105c5b436c2a).

The [targeted PostgreSQL baseline](https://app.buildbuddy.io/invocation/cbc91ea6-1634-400c-9566-258b5f1dbfdb)
measured all 63 reported functions. It found three blocking scores:
`get_relationship_observations` (132), `state_write_effect` (90), and
`store_identity_prototype_on_connection` (50.88). The graph tests brought
the first two down to **11.41** and **21.87** respectively. The observation
reader keeps tenant-scoped SQL together with AGE's two decoding formats. The
state projection keeps reserved fields, provenance and numeric validation in
one operation before signing. Both merit direct branch coverage, with no
separate production abstraction.

The prototype regression demonstrated that a caller could mutate the vector
during GOL authorization, causing SQL to receive a different embedding from
the signed proposal. The write now uses the same owned snapshot for both and
validates dimensions once. The regression passes and the write scores
**12.10**. All 63 functions in that targeted collection were measured and
none exceeded 30. The remaining branches concern missing provenance and
durable mapping conflicts.
[Prototype regression before correction](https://app.buildbuddy.io/invocation/50102be2-19d1-447e-ae68-85a6d8848d6e)
· [Prototype correction and coverage passed](https://app.buildbuddy.io/invocation/432314ff-8f9e-4226-98ae-1c31be0f40bd).

The declarative metadata and vector test checkpoint reduced Vision diagnostics
to **826**. The report exposed an incompatibility between `ClassVar` and
SQLAlchemy's descriptor declaration, so the shared metadata type follows the
framework declaration without the class-variable marker.
[SQL metadata and test doubles strict report](https://app.buildbuddy.io/invocation/523f7ae8-a380-413f-b767-0f3c2622446f).

The intermediate `insert_entity_states_batch_on_connection`
score of 30 reflects the cohesive transaction and receipt assembly. The
next priority there is branch evidence for geometry and the signed receipt
path. The authorization replay and the Python strict replay also include
the formatting and import ordering fixes reported by Ruff in the prior
checkpoint.
[Authorization and architecture replay passed](https://app.buildbuddy.io/invocation/c84a60da-a080-4b1b-82a5-e62cb00f9cf3).

The connection codec flag is attached to the physical connection and only
recorded after successful registration. The PostgreSQL graph test doubles
now expose lease factories and executes directly for assertions. Their
actual client and connection doubles are constrained by the real driver
specifications. All three PostgreSQL targets passed the contract replay.
[Vector and codec contracts](https://app.buildbuddy.io/invocation/3e645fcc-559e-4965-a26a-c0df2db8c28d)
· [Driver test double contracts](https://app.buildbuddy.io/invocation/16fdd48d-ca17-4015-8c30-2b463277e748).

#### Telemetry, Ray driver, routing and actor fixtures

Reviewed `telemetry/{context,logging,tracing}.py`, `streaming/{app,security}.py`,
`tests/adapters/test_routing.py` and the command fixtures in
`tests/actors/test_actor_processor.py`. Trace links narrow carrier elements
once and preserve first-seen order without copying the deduplicated keys.
The log adapter treats untyped structured fields as opaque values at its
boundary before deriving typed names and messages. A narrow stub describes
only the instrumentation calls Vision uses from the pinned OTel logging
wheel (0.66b1). The wheel digest matched `uv.lock`. The lazy Ray import
exposes the broker's existing driver protocol at one composition point.
[Telemetry and PostgreSQL model replay](https://app.buildbuddy.io/invocation/6a9d4ad4-9ab9-4e0e-8b44-acda94c55e78)
· [OTel stub and telemetry validation passed](https://app.buildbuddy.io/invocation/13287d4f-cd3c-4c32-af97-531257e5ed02)
· [Ray driver validation passed](https://app.buildbuddy.io/invocation/99a4bee3-18ec-4dbd-bc51-7894b5c81c72).

Routing fixtures build validated commands and parameter sets before dispatch,
then inspect the actual Scribe wire request through a typed JSON boundary.
The denial test explicitly selects the real authorization function. Actor
fixtures use command enums and GOL wire aliases, and fail immediately if
their lease-only gateway is used to resume or authorize effects. Strict
diagnostics declined from **801** to **751** after routing (all 50 routing
test diagnostics removed) and then to **730** after the actor fixture lot.
Three production diagnostics remained at the Ray and OTel boundaries.
The subsequent BuildBuddy report confirmed **zero** production diagnostics
and **654** in tests, including the first graph driver fixture replay.
[Routing tests](https://app.buildbuddy.io/invocation/0128b9ff-cbf1-4ed8-b565-897c3fe78fd3)
· [Routing strict report](https://app.buildbuddy.io/invocation/8448d1b6-5459-4aca-a5b4-b1885cf5c155)
· [Actor, routing and architecture replay](https://app.buildbuddy.io/invocation/4244d285-8847-4074-a321-189cf60b568e)
· [Actor strict report](https://app.buildbuddy.io/invocation/a5314c67-c7fe-42fc-a682-72d949b1cce9)
· [Production-boundary strict report](https://app.buildbuddy.io/invocation/297769b8-58c7-4617-a810-6f8f753746bb).

#### Identity resolution, observation persistence and test contracts

Reviewed `compute/{helpers,tasks}.py`, `tests/compute/tasks.py` and its build
target. Batch resolution owns alignment, ordering and task-group shutdown.
Each worker owns one inference envelope. The native identity path performs
candidate discovery and inference outside the lock, then confirms the
catalogue and publishes a prototype in the same tenant transaction. The
sink prepares event and entity effects before obtaining receipts. The
transactional writer persists the authorized graph, vectors and outbox while
the caller retains the live permit. Sink admission now rejects arrays
containing non-object items at the actor boundary.
[Malformed sink input regression before correction](https://app.buildbuddy.io/invocation/0bccb585-7daa-43b8-8c04-61f30714d29b)
· [Sink correction, consumers and architecture](https://app.buildbuddy.io/invocation/a23aeff0-dccf-4751-b7e5-8d5c79954a5d).

The [targeted compute evidence](https://app.buildbuddy.io/invocation/8939f286-d7b3-4dce-a809-0a2d95b4d685)
measured all functions reported for `compute/tasks.py` with no score above
30. Resolution fell from **214.46** to **28.31**, and the sink from
**194.21** to **29.33**. Cancellation, multiple simultaneous worker
failures, malformed entity effects, missing or surplus receipts and
no-effect paths now have contract tests. High intermediate scores in batch
resolution, sink admission and entity preparation (**27.80**) retain
cohesive responsibilities. The native confirmation (**11.54**) and per-item
resolution (**19.83**) still warrant additional evidence for failed
confirmation, legacy fallback and spatial metadata. The relationship
projection (**10.37**) and endpoint binding (**10.10**) each retain the
validation and output of a single boundary.

Reviewed `adapters/builtin.py`, `application/execution.py` and their actor
and application tests. Execution depends on the admission scope it holds
during a command. Tests supply that scope directly without casting a
partial double to the full runtime manager. Reviewed
`tests/adapters/test_memory.py` and its build target for typed Scribe
requests, captured SQL inputs and HTTP shutdown on assertion failure.
The streaming handler tests exercise public ingress, retain the admission
check inside the fake permit, and validate emitted commands and lineage
using the wire models. The causal tests now opt into fake permits only when
testing SQL, leaving the cache denial on the real authority path.
[Memory and actor tests](https://app.buildbuddy.io/invocation/5b200de4-0808-4fb1-904f-21813f28b7b8)
· [Streaming handlers and FastStream tests](https://app.buildbuddy.io/invocation/58fa0b05-ccb5-4c1e-8344-8ddf26b81719)
· [Causal contract replay passed](https://app.buildbuddy.io/invocation/d25e856e-8631-4e4b-af9a-e6e2e688f957).

The latest completed report at the streaming checkpoint shows **497**
diagnostics, all in tests. It was down from 654 after explicit read and write
callbacks, concrete fixture values, and assertions over the wire contracts.
The next strict checkpoint reported **486** diagnostics, all in tests.
The complete Vision test replay passed. Its combined LCOV report contained
two representations of the Python branches. For `resolve_entities_batch`,
the targeted replay recorded 37 hits across 46 branch entries. The
recursive replay had the same line and branch hits but added 28 uncovered
entries with textual destinations such as `jump to line 393`. The two
representations cannot be treated as independent branches. The replay now
excludes the nested coverage harness from LCOV collection and runs that
harness separately at the existing 80% threshold. The recursive CRAP scores
remain provisional pending the verification of that boundary.
[Streaming strict report](https://app.buildbuddy.io/invocation/162f53d6-b8da-4355-899b-2b3c919e385c)
· [Vision coverage milestone](https://app.buildbuddy.io/invocation/75f1e19e-75b1-4bc7-b015-fa17220d1207)
· [Vision typing milestone](https://app.buildbuddy.io/invocation/32eb088b-5b87-4434-b49f-825ebe4362cb).

#### Vector connector and separated coverage validation

Replayed the vector connector tests through public similarity, existence and
persistence calls. The fixtures use validated PostgreSQL configuration and
explicit lease, cursor and execute mocks. Statement timeout uses the
connector's validated integer and retains the one-millisecond minimum.
The public tests cover codec registration across leases, tenant scoping,
and failures before connection acquisition. The native identity fixture
now describes the H3 point factory and its async generator scopes directly.
[PostgreSQL contracts passed](https://app.buildbuddy.io/invocation/1d277c6a-0f13-4a40-8d05-689b7c68ac1c)
· [Native identity contracts passed](https://app.buildbuddy.io/invocation/b9e550c4-bfdf-4cb2-bd15-127a36724d53).

The original recursive capture measured 434 of 480 source entries, with
46 declarations marked not applicable and 44 provisional blocking scores.
The separate 80% coverage gate passed. The recursive CRAP replay without
that nested harness passed and reported 9 blocking scores. Of the 434
applicable source functions, all were measured, 358 scored below 10, and
67 scored from 10 through 30. The separate coverage gate remains in force. The latest strict replay also includes typed
constructor fixtures for the compute pool and explicit state input types.
[Vision coverage gate passed](https://app.buildbuddy.io/invocation/d830bf7a-d7dc-4be2-a8de-a178479c812e)
· [Recursive CRAP replay](https://app.buildbuddy.io/invocation/d524ffec-d69c-42ea-99a2-5b54760d36a8)
· [Compute and architecture replay](https://app.buildbuddy.io/invocation/cc2df5bd-c4f4-4c80-a6eb-5da924b1c0a8)
· [Latest strict replay](https://app.buildbuddy.io/invocation/653562c2-42e5-44db-ae8e-40b4b2fcac9f).

The vector checkpoint measured **425** strict diagnostics, all in tests,
down from 486. Compute and architecture passed. Kafka normalization now
projects the legacy envelope and the typed observation in separate branches
and checks source-bound admission before projecting payload fields. It still
removes the opaque admission handle from the downstream raw payload.
[Vector strict report](https://app.buildbuddy.io/invocation/c2bbc4bd-5eeb-4997-b09e-e7af35f053cc)
· [Kafka input and consumer replay](https://app.buildbuddy.io/invocation/e26b39a9-167a-4c23-ace4-f095271a6119)
· [Kafka strict replay](https://app.buildbuddy.io/invocation/3c6f644e-7a14-4a86-a99a-1c5a27df3fd0).

The Kafka schema, resolver, and streaming consumer replay passed after the
normalizer split. The outbox fixture exposes SQL, relationship writes and
dead-letter publication as explicit async mocks. Its assertions verify
the operations were awaited. Its coverage replay passed.
[Kafka boundary passed](https://app.buildbuddy.io/invocation/e26b39a9-167a-4c23-ace4-f095271a6119)
· [Outbox coverage replay](https://app.buildbuddy.io/invocation/375d16db-8826-4eed-858a-2ea3e06d001f).

The Kafka strict checkpoint measured **411** Vision diagnostics, all in
tests. The recursive CRAP capture predates the Kafka normalizer refactor.
Its largest remaining scores were native decision projection (79.98),
actor resolution (72.00), and state projection (50.69).
[Kafka strict checkpoint](https://app.buildbuddy.io/invocation/3c6f644e-7a14-4a86-a99a-1c5a27df3fd0)
· [Recursive CRAP evidence](https://app.buildbuddy.io/invocation/d524ffec-d69c-42ea-99a2-5b54760d36a8).

#### Actor thresholds, causal admission and native decision provenance

A zero resolution threshold now overrides the configured default. A malformed
threshold is rejected before the native resolver is created. Causal steps
validate the requested outcome and parse the slice before acquiring
PostgreSQL resources. Actor-level tests cover downstream command data,
selector defaults, and native resolver reuse. The targeted CRAP scores for
the actor resolve, sink, and causal paths were **8.00**, **21.22**, and
**10.50**. The intermediate scores cover cohesive dispatch and projection
responsibilities. The final threshold typing adjustment passed its
targeted compute replay.
[Zero threshold regression](https://app.buildbuddy.io/invocation/429ef5a8-bdb3-4397-a6f3-e412711985f1)
· [Causal storage regression](https://app.buildbuddy.io/invocation/9b042bb4-b69c-4bbe-ab6c-487558f927c4)
· [Actor CRAP evidence](https://app.buildbuddy.io/invocation/8b74fead-b5c1-4020-bb10-667313642bd8)
· [Threshold follow-up passed](https://app.buildbuddy.io/invocation/9792a960-22e7-4540-80e6-c623481b7eb2).

The identity adapter verifies that a native host reference identifies the
same backend and snapshot as the authorized candidate domain. It scans
existing candidates only when the native result selects an existing latent
identity, preserving the previous last-match behavior. Cases cover host
assignment, latent assignment, noise and mismatched references. The native
decision projection improved from **79.98** to **19.56**. Its branches
remain together because they define the native-to-domain result contract.
[Identity regressions](https://app.buildbuddy.io/invocation/3d4e0a72-3c4e-4f3b-b296-55cf0158a331)
· [Identity contracts and CRAP](https://app.buildbuddy.io/invocation/648ecbc7-8ab6-4404-95f5-f4e842dcb4e1).

The authorization and architecture replay passed. The outbox parser
scored **25.58** on its targeted evidence. Its recursive checkpoint
score was 40.63, so this discrepancy remains open pending a replay of
the same scope. The Kafka tests now exercise the public normalizer and
canonical wire model. All four Kafka and streaming targets passed, and the
strict report measured **378** remaining diagnostics, all in tests. New
state projection tests exercise incomplete coordinates, bounded scalar
evidence and filtering of non-finite or non-numeric values. Their CRAP
replay is pending.
[Authorization contracts and architecture](https://app.buildbuddy.io/invocation/69160114-4c6c-4913-a4dc-cda60aa2fcdd)
· [Kafka public contracts passed](https://app.buildbuddy.io/invocation/01d26f6a-bbc8-41ed-bb6c-1f0caf9cb79f)
· [Latest strict report](https://app.buildbuddy.io/invocation/b81b4bba-8b7a-4772-a850-e565f3bda341)
· [State projection CRAP replay](https://app.buildbuddy.io/invocation/71b24d06-a206-4afb-bc8d-eb635d58172b).

#### Vision handoff

The review was suspended in favor of Gateway. The existing Vision fixes,
test changes and coverage evidence are retained. The last retrieved strict
report contains **375** diagnostics, all in tests. It includes 237 dynamic
types, 90 private-member accesses and 48 other diagnostics. Residual work
includes typed doubles in the actor, PostgreSQL and streaming tests,
remaining private assertions and a source-by-source review of the
production files and configuration not yet inventoried. The 80% Vision
coverage gate passed on its recorded checkpoint.

The completed recursive CRAP capture measured all 434 applicable functions
and had nine scores above 30. Subsequent targeted measurements brought
actor resolution, sink and causal dispatch, native identity decision,
state projection (19.42), and the routing adapter constructor (6.97) below
30. Causal signed state loading remains blocking at 39.33. Tests now
exercise mismatched timestamps and malformed signed scalar pairs. The
outbox parser has a new direct-array and subject-relation regression lot
still to be measured. Confirm the outbox and Kafka normalization scores and
all other former blockers on one current recursive capture. Review
intermediate scores and obtain current full gate evidence before closing
Vision.
[Strict report](https://app.buildbuddy.io/invocation/db225f03-5855-4714-9620-bbaa5244b3dd)
· [State projection](https://app.buildbuddy.io/invocation/71b24d06-a206-4afb-bc8d-eb635d58172b)
· [Router](https://app.buildbuddy.io/invocation/a3f75fbc-ee7e-47fd-9313-23b1b0b5bdce)
· [Causal states](https://app.buildbuddy.io/invocation/7c93dd91-f3a7-4063-8bda-de8cf94f46c9)
· [Latest recursive capture](https://app.buildbuddy.io/invocation/a36a7f7d-6a10-464c-a88f-4f55a7d78a99).

### Vision strict typing baseline by source of propagation

The causal checkpoint reported 1,249 diagnostics across Vision, with 339 in
production code and 910 in tests. The table counts continuation lines as
part of their diagnostic and groups each diagnostic by its BasedPyright rule.

| Rule | Count |
| --- | ---: |
| `reportAny` | 725 |
| `reportPrivateUsage` | 131 |
| `reportArgumentType` | 78 |
| `reportUnknownMemberType` | 64 |
| `reportUnknownVariableType` | 54 |
| `reportCallIssue` | 40 |
| `reportDeprecated` | 37 |
| `reportUnknownArgumentType` | 31 |
| `reportIndexIssue` | 20 |
| `reportUnknownLambdaType` | 15 |
| `reportInvalidCast` | 14 |
| `reportOptionalSubscript` | 11 |
| `reportUnusedFunction` | 7 |
| `reportUnnecessaryIsInstance` | 5 |
| `reportMissingTypeStubs` | 3 |
| `reportReturnType` | 3 |
| `reportAttributeAccessIssue` | 2 |
| `reportIncompatibleMethodOverride` | 2 |
| `reportOperatorIssue` | 2 |
| `reportOptionalMemberAccess` | 2 |
| `reportUnusedVariable` | 2 |
| `reportGeneralTypeIssues` | 1 |

The largest production clusters start at untyped inference payloads and
graph evidence in compute, psycopg result rows and JSON in persistence,
and the untyped Amarth result dictionary. Test diagnostics concentrate
around dynamic mocks, especially assertions reached through attributes
of psycopg doubles, and direct access to private implementation details.
Optional and index errors require checking the underlying state or row
shape. Call and argument errors require reconciling the two contracts
at their boundary.

<details>
<summary>BasedPyright counts per Vision file</summary>

| File | Count | Most frequent rules |
| --- | ---: | --- |
| `tests/postgres/test_graph.py` | 177 | `reportAny` (170), `reportDeprecated` (3), `reportPrivateUsage` (2) |
| `tests/postgres/test_vector.py` | 85 | `reportAny` (67), `reportPrivateUsage` (10), `reportDeprecated` (6) |
| `src/galadril_vision/compute/tasks.py` | 71 | `reportAny` (54), `reportPrivateUsage` (5), `reportUnknownVariableType` (5) |
| `tests/compute/tasks.py` | 69 | `reportAny` (53), `reportUnknownLambdaType` (4), `reportDeprecated` (3) |
| `tests/actors/test_actor_processor.py` | 55 | `reportAny` (22), `reportPrivateUsage` (16), `reportArgumentType` (10) |
| `tests/streaming/test_streaming_handlers.py` | 54 | `reportArgumentType` (28), `reportPrivateUsage` (6), `reportIndexIssue` (5) |
| `tests/adapters/test_routing.py` | 50 | `reportIndexIssue` (15), `reportArgumentType` (11), `reportOptionalSubscript` (10) |
| `tests/postgres/test_client.py` | 48 | `reportAny` (31), `reportPrivateUsage` (9), `reportUnknownArgumentType` (4) |
| `tests/streaming/test_faststream_app.py` | 48 | `reportAny` (34), `reportPrivateUsage` (10), `reportInvalidCast` (2) |
| `src/galadril_vision/compute/helpers.py` | 40 | `reportUnknownVariableType` (17), `reportUnknownMemberType` (10), `reportUnusedFunction` (6) |
| `tests/adapters/test_memory.py` | 40 | `reportAny` (23), `reportArgumentType` (7), `reportCallIssue` (7) |
| `src/galadril_vision/connectors/authz/outbox.py` | 33 | `reportAny` (21), `reportUnknownMemberType` (7), `reportUnknownVariableType` (4) |
| `tests/authz/test_flusher.py` | 33 | `reportAny` (18), `reportPrivateUsage` (15) |
| `tests/postgres/test_models.py` | 29 | `reportAny` (29) |
| `tests/test_pipeline_storage.py` | 29 | `reportAny` (27), `reportPrivateUsage` (1), `reportUnusedFunction` (1) |
| `src/galadril_vision/causal/runner.py` | 27 | `reportAny` (19), `reportUnknownArgumentType` (3), `reportUnknownVariableType` (3) |
| `src/galadril_vision/connectors/postgres/graph.py` | 23 | `reportAny` (13), `reportArgumentType` (3), `reportUnknownArgumentType` (2) |
| `tests/authz/test_writer.py` | 21 | `reportPrivateUsage` (11), `reportAny` (10) |
| `tests/identity/test_licorne.py` | 21 | `reportPrivateUsage` (5), `reportUnknownLambdaType` (5), `reportDeprecated` (4) |
| `src/galadril_vision/connectors/kafka/schemas.py` | 20 | `reportUnknownMemberType` (12), `reportUnknownVariableType` (8) |
| `tests/causal/test_runner.py` | 20 | `reportPrivateUsage` (9), `reportInvalidCast` (5), `reportDeprecated` (4) |
| `tests/kafka/test_schemas_validator.py` | 17 | `reportPrivateUsage` (11), `reportArgumentType` (2), `reportUnknownVariableType` (2) |
| `src/galadril_vision/streaming/timer.py` | 15 | `reportAny` (5), `reportUnknownMemberType` (4), `reportUnknownVariableType` (3) |
| `src/galadril_vision/connectors/postgres/vector.py` | 14 | `reportAny` (8), `reportCallIssue` (1), `reportDeprecated` (1) |
| `tests/pipeline/test_ledger.py` | 14 | `reportAny` (14) |
| `tests/test_main.py` | 14 | `reportAny` (14) |
| `src/galadril_vision/streaming/handlers.py` | 13 | `reportAny` (10), `reportUnknownArgumentType` (1), `reportUnknownMemberType` (1) |
| `src/galadril_vision/telemetry/tracing.py` | 11 | `reportAny` (8), `reportUnnecessaryIsInstance` (2), `reportUnknownVariableType` (1) |
| `tests/test_telemetry.py` | 11 | `reportPrivateUsage` (4), `reportAny` (3), `reportUnusedVariable` (2) |
| `src/galadril_vision/streaming/app.py` | 10 | `reportArgumentType` (5), `reportUnknownMemberType` (4), `reportInvalidCast` (1) |
| `tests/application/test_execution.py` | 10 | `reportInvalidCast` (5), `reportDeprecated` (4), `reportArgumentType` (1) |
| `tests/compute/helpers.py` | 10 | `reportPrivateUsage` (9), `reportArgumentType` (1) |
| `tests/security/test_spicedb_contract.py` | 10 | `reportAny` (9), `reportDeprecated` (1) |
| `tests/ontology/test_ontology_runtime.py` | 9 | `reportCallIssue` (6), `reportArgumentType` (3) |
| `tests/security/test_kafka_security_pipeline.py` | 9 | `reportAny` (8), `reportUnknownArgumentType` (1) |
| `src/galadril_vision/connectors/postgres/models.py` | 8 | `reportAny` (8) |
| `src/galadril_vision/streaming/security.py` | 8 | `reportCallIssue` (7), `reportDeprecated` (1) |
| `src/galadril_vision/connectors/authz/spicedb.py` | 7 | `reportAny` (3), `reportAttributeAccessIssue` (1), `reportMissingTypeStubs` (1) |
| `src/galadril_vision/adapters/memory.py` | 6 | `reportAny` (2), `reportArgumentType` (1), `reportCallIssue` (1) |
| `src/galadril_vision/application/execution.py` | 6 | `reportCallIssue` (6) |
| `tests/test_runtime.py` | 6 | `reportAny` (6) |
| `src/galadril_vision/telemetry/logging.py` | 5 | `reportAny` (4), `reportMissingTypeStubs` (1) |
| `tests/kafka/test_producer.py` | 5 | `reportAny` (4), `reportDeprecated` (1) |
| `tests/ontology/test_registry_runtime.py` | 5 | `reportAny` (3), `reportMissingTypeStubs` (1), `reportUnknownMemberType` (1) |
| `tests/postgres/test_eskg_contract_e2e.py` | 5 | `reportAny` (2), `reportPrivateUsage` (2), `reportDeprecated` (1) |
| `src/galadril_vision/application/ontology.py` | 4 | `reportUnknownVariableType` (3), `reportAny` (1) |
| `src/galadril_vision/common/config.py` | 4 | `reportAny` (2), `reportUnknownArgumentType` (2) |
| `src/galadril_vision/common/pipelines.py` | 4 | `reportUnknownVariableType` (2), `reportAny` (1), `reportUnknownArgumentType` (1) |
| `src/galadril_vision/actors/processor.py` | 3 | `reportAny` (3) |
| `tests/streaming/test_streaming_timer.py` | 3 | `reportAny` (2), `reportPrivateUsage` (1) |
| `src/galadril_vision/adapters/routing.py` | 2 | `reportAny` (2) |
| `src/galadril_vision/streaming/codec.py` | 2 | `reportCallIssue` (1), `reportGeneralTypeIssues` (1) |
| `src/galadril_vision/telemetry/context.py` | 2 | `reportDeprecated` (2) |
| `tests/streaming/test_ray_dispatch.py` | 2 | `reportArgumentType` (2) |
| `src/galadril_vision/actors/dispatcher.py` | 1 | `reportUnknownMemberType` (1) |
| `tests/test_coverage_gate.py` | 1 | `reportPrivateUsage` (1) |

</details>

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

An independent follow-up reviewed the runtime initialization order in
`platform/telemetry/src/lib.rs` and the binary shutdown paths in Gateway,
Intake, Registry and Document Compiler. Export queues remain bounded;
exporters are constructed before the process subscriber is installed, and
global providers are published only after that ownership point succeeds.
Resource naming matches the contract registry. No further lifecycle or
signal-contract change was justified by this review.

## MCP core review

The service owns token verification and public transport. Scribe and plugins
use the core delegation adapter. Gateway authority remains bound to the
registered resource. Reviewed exact OAuth identifiers, the shared JWKS cache,
cancellation, provider result parsing, legal input constraints and mail draft
envelope rules.

An independent follow-up traced `GatewayVerifier.verify_token` through the
live Gateway authorization call and `delegated_call` through grant exchange
and provider execution. The core retains host-owned `DraftInput` validation;
the workspace contract now imports it from `galadril_mcp_core` rather than
depending on the Utils plugin. No additional authorization or ownership
regression was found in the reviewed call paths.

## Focused Amarth discovery follow-up

The PCMCI-only `discover_graph` facade and its tests were reviewed against the
historical `test_discovery.py` typing suppression. The suppression and the two
inference-package suppressions listed in `build/quality/INVENTORY.md` are
already absent at this branch; their corresponding fixes are present in
commits `a5625b0d3`, `27872eae8` and `3b87390a3`. The facade accepts only the
enum or its canonical wire name and rejects unsupported methods before
constructing the discoverer. `//platform/amarth/tests:test_discovery` passed
locally with `--lockfile_mode=error`. This is a focused contract review, not a
verification of the full Amarth package.

## Focused Gateway upload follow-up

The GraphQL handler validates the session before constructing its request
context from verified claims (`services/gateway/src/adapters/inbound/graphql/server.rs:275-301`);
the upload resolver forwards that tenant, actor, issuer and authorization
context (`services/gateway/src/adapters/inbound/graphql/schema.rs:4021-4041`).
`UploadService.complete_upload` validates the destination, authorizes the
tenant/group, checks the exact owner-scoped staging capability, reads its ETag,
obtains a GOL admission for that revision, and only then requests promotion
(`services/gateway/src/application/usecases/uploads.rs:170-277`). The GOL host
derives its actor and approved ingress floor, binds the source and revision,
and removes interactive MFA from the worker facts
(`services/gateway/src/application/usecases/gol/host.rs:178-244`). S3 verifies
the ETag again, uses conditional copy, replaces client metadata, and deletes
staging only after the copy succeeds
(`services/gateway/src/adapters/outbound/storage/s3.rs:165-253`).

The post-copy SpiceDB relationships are sequential and failure-audited
(`services/gateway/src/application/usecases/uploads.rs:279-300`). No repair or
compensation path was found in the reviewed upload call chain. Thus a failure
after promotion can leave an immutable object with incomplete authorization
relationships; whether an operational reconciler covers this state remains
unknown. Do not retry by weakening the S3 write-once check. The focused
`//services/gateway:gol_upload_test` passed locally with the strict lock, and
the same target passed Bazel Rustfmt/Clippy aspects under
`--config=engineering-rust`. Gateway and workspace conformance remain pending.

## Intake dedicated conformance review

Scope is `services/intake`, with Registry, Gateway, and Vision inspected only at
the interfaces Intake uses. The [baseline LCOV and Crapper report](https://app.buildbuddy.io/invocation/3ae6adf5-9119-46e5-99f2-2813297c81fb)
identifies 110 function rows, including 13 scores above 30, three missing
integration-test rows and nine declarations without bodies. No sources
outside Intake were changed for this checkpoint.

| File | Review and disposition |
| --- | --- |
| `services/intake/BUILD.bazel`, `Cargo.toml`, `src/lib.rs`, `src/main.rs` | Use one production library for the executable and both test targets. Keep the binary, image and push labels. The composition root owns the service, which the serial Kafka consumer borrows. Keep the dependency lock intact. |
| `src/adapters/mod.rs`, `src/adapters/spi/mod.rs`, `src/adapters/spi/kafka/mod.rs`, `src/adapters/spi/storage/mod.rs` | Reviewed module direction, topic creation and the concrete public exports. Kafka treats an already existing notification topic as available. |
| `src/adapters/spi/kafka/consumer.rs` | Notification decoding and trusted processing stay serial. Stop before committing a failed notification or skipping an unconfirmed commit. Tested against the librdkafka mock broker. |
| `src/adapters/spi/kafka/producer.rs` | Retain Avro dependency order, alias collision rejection and canonical Kafka headers. A successful schema registration ID suffices; remove the follow-up lookup. Test actual JSON publication against the mock broker. |
| `src/adapters/spi/pipelines.rs` | Decode wire publications separately from tenant validation and catalog I/O. Registry assigns the runtime revision to the published view's head field. Validate UTF-8 before parsing the definition and preserve the pinned revision in Vision headers. |
| `src/adapters/spi/storage/s3.rs` | Read Gateway-owned metadata from the configured raw bucket. Drop the unused upload, tag encoding and listing paths. Validate length before collecting and keep the SDK-owned byte buffer. Tests cover a cross-bucket request, Gateway metadata, a readable object and an oversized response. |
| `src/application/layers.rs` | Retain replay-stable source identities and the shared observation envelope. Cover explicit coordinates, geometry fallback and each extension classification. |
| `src/application/mod.rs` | Keep the port-level OTLP span explicit and let LLVM map the body of the orchestration separately. Routes, payload access and publication stay behind the validated delegation. Remove the tenant copy and shared ownership of ports with one owner. |
| `src/application/parser.rs`, `src/application/pipeline.rs` | Reviewed structured and reference parsers, schema discovery and canonical path checks. Keep the existing accepted formats and canonical directory traversal rules for this checkpoint. |
| `src/application/router.rs` | Keep the bounded compiled route cache and deterministic publication order. The router owns the catalog; cached rule snapshots retain shared ownership because the cache and an active lookup can hold the same snapshot independently. |
| `src/config.rs` | Redact credentials from bootstrap diagnostics. Remove unused clone and debug capabilities from configuration structures, keeping diagnostic region and bucket. |
| `src/domain/mod.rs`, `src/domain/models.rs`, `src/domain/ports.rs`, `src/domain/object_key.rs` (formerly `upload_key.rs`) | Remove obsolete upload models and methods after checking callers. Make identity fields private and route callers through validated construction and borrowed accessors. Keep the accepted key alphabet and reserved names while validating without creating a sanitized copy. |
| `src/telemetry.rs` | Reviewed bounded two-header W3C carrier, span metadata and existing context tests. No telemetry header formats changed. |
| `tests/pipeline_integration_tests.rs` | Build and run the existing cross-tenant CSV/JSON integration test with Bazel. Use checked JSON access and exercise the real ingestion service with mocked storage and publication ports. |

| Failure | Owner and durable state | Recovery and evidence |
| --- | --- | --- |
| Processing fails after a broker read | Intake consumer leaves the broker commit unchanged | Restart replays from the last commit. An already published record may be delivered again. [Kafka regression before correction](https://app.buildbuddy.io/invocation/b8d67d2e-5faf-4704-baa0-502ac94a2e4c). |
| Commit reply fails | Broker owns the durable offset | Stop consumption rather than commit a later offset. Restart follows the broker's last confirmed position. No dead-letter policy was added; a permanent failure can block progress until resolved. |
| Foreign bucket or invalid admission | Storage and domain validation run before business publication | Reject before downloading the object. The S3 fixture and admission unit tests exercise both sides of the boundary. |
| Schema registration succeeds and the secondary read is unavailable | Registry has registered the schema | Use the returned ID. [Avro regression before correction](https://app.buildbuddy.io/invocation/1247cd43-f024-4248-9914-e69afa336d71). |
| Configuration is formatted for diagnostics | Configuration owns static storage credentials | Omit both credential fields. [Debug regression before correction](https://app.buildbuddy.io/invocation/9a932054-00af-4f80-91e0-76ec084bc88c). |

The restored [integration test](https://app.buildbuddy.io/invocation/d0f23147-e819-44cd-848b-e33bd76f257c)
passed before the ownership changes. An [intermediate engineering check](https://app.buildbuddy.io/invocation/d5aa6100-5253-4d4e-a0e6-d8b008b92237)
passed unit and integration targets, Rustfmt, Clippy, Rustc, architecture and
Rustdoc on BuildBuddy with the strict lock. The corresponding
[intermediate LCOV](https://app.buildbuddy.io/invocation/07d300f3-5b20-4622-869c-7a69e0bd1bc8)
measured 100 rows, six scores above 30 and one missing executable entry
point. The integration harness mapped most ingestion error closures and omitted
the successful body generated by the tracing macro. The explicit span
restored coverage attribution and kept the trace contract.


### Intake validation and CRAP

BuildBuddy passed unit and integration targets, the Rust compiler, Rustfmt,
Clippy with denied warnings, Rustdoc and the architecture rules on the final
source. The OCI index test passed for amd64 and arm64. Every targeted run
used `--lockfile_mode=error`. [Engineering checks](https://app.buildbuddy.io/invocation/99c026bb-60b8-4a2e-b5b3-a0ac6f3e71d2)
· [OCI index](https://app.buildbuddy.io/invocation/1f7fc64b-7e34-4acb-935e-d698272af664).

| Intake function inventory | Before | After |
| --- | ---: | ---: |
| CRAP below 10 | 68 | 78 |
| CRAP 10 through 30 | 17 | 18 |
| CRAP above 30 | 13 | 0 |
| Applicable with missing evidence | 3 | 1 |
| Declarations without bodies | 9 | 6 |
| Measured executable functions with zero hits | 27 | 6 |

The final uncached Bazel LCOV profile includes the library and integration
targets. The retrieved report and its receipt matched their BuildBuddy
content digests and the receipt's LCOV digest. Crapper returns a nonzero
workspace gate outcome on scoped coverage. The per-function figures above
are restricted to Intake. [Final LCOV and Crapper report](https://app.buildbuddy.io/invocation/77916e46-a3c0-4aae-b70e-5e156c07f258).

The only missing applicable function is the binary entry point
`services/intake/src/main.rs::main`. The library and integration test
executables do not invoke the process entry point. The separate pipeline
lifecycle test launches the release OCI image and does not export a Rust
LLVM profile from that container. Zero-hit measured functions are counted
separately from this missing entry. The two Vision streaming consumer
targets passed on BuildBuddy. [Vision consumer contracts](https://app.buildbuddy.io/invocation/632c90e5-aea6-4b27-b63d-6a42f31ed71c).
Intake was closed at the user's direction while the optional full release path
was still running. BuildBuddy had built the target and had no test verdict
at closure. [Gateway–Intake–Vision lifecycle](https://app.buildbuddy.io/invocation/12253a0f-99c1-4ef6-a0ed-9cd1d8292c36).

| Intermediate CRAP findings | Review |
| --- | --- |
| Kafka consumer `new` 20.00, topic `ensure_topic` 20.00, S3 `new` 12.00 and configuration `load` 20.00 | Zero hits in the library harness. These are bounded startup operations exercised by the release lifecycle path when it reaches Intake. |
| Kafka `run` 18.11 and `ingest` 18.07 | Preserve the offset state transitions and end-to-end admission order. Tests exercise failed ingestion before commit, successful multi-record routing and the real producer's Kafka headers. |
| Producer `compile_and_register_schemas` 12.21 and `schema_registration_plan` 12.36 | Keep dependency planning, schema validation and ordered registration cohesive. Tests use bundled schemas, reject invalid roots and references, and register against an HTTP fixture. |
| S3 `sanitize_key` 10.10, `validate_component` 15.00, `canonical_subject` 15.00 and `require_trusted_ingestion` 15.00 | Keep each validation contract together. Cover boundary lengths, reserved names, exact tenant membership, malformed subjects and unsuccessful admission. Both subject and admission functions have 100% mapped line coverage. |
| Extension classification 10.00 and `parse_content` 13.57 | Keep one authoritative mapping for each input vocabulary. Tests cover every extension family and distinct structured and reference parsers. |
| `discover_local_schemas` 18.31, `resolve_event_routes` 19.27 and `fetch_tenant_rules` 22.30 | Keep the traversal, route selection and publication compilation coherent. The existing tests cover canonical path de-duplication, filter isolation and failures from the catalog. |
| Integration test 23.00 | It drives both tenant routes and all three broker calls in one scenario. Mapped line coverage is 99.45%. |


## Focused Intake admission follow-up

The contract requires Gateway's opaque admission on every raw object and says
missing admission fails closed (`docs/src/architecture/plugin-ontologies.md:136-141`).
Intake reads `authz-gol-admission` from Gateway-replaced S3 metadata
(`services/intake/src/adapters/spi/storage/s3.rs:305-322`) and validates the
context before routing or publishing (`services/intake/src/application/mod.rs:163-189`).
The prior `AuthzHints::require_trusted_ingestion` validated the admission only
when present, so the accepted context could omit a mandatory GOL capability.
A new regression failed on that behavior before the implementation changed.
Intake now requires a nonempty, bounded, whitespace-free, control-free
admission and carries that requirement in the field documentation. Valid
lineage fixtures supply a Gateway admission. The complete
`//services/intake:intake_test` target passes with `--lockfile_mode=error`, as
do its strict Bazel Rustfmt/Clippy aspects; `cargo +nightly fmt --check -p intake`
also passes. Stable `cargo fmt --check -p intake` cannot apply the
workspace's nightly-only rustfmt settings. This focused contract fix does not
complete the remaining Intake or service source review.

## Focused Registry Python client follow-up

`list_published_pipelines` and `get_runtime_pipeline` previously serialized
caller-supplied tenant strings without the local `_validated_tenant` guard used
by the other tenant-scoped RPCs
(`platform/registry/python/galadril_registry_api/client.py:164-174,289-336`).
A regression expecting `../foreign` to fail before transport initially failed
with the fake channel receiving an RPC. Both methods now validate at request
construction. `//platform/registry/python/tests:test_client` passes with the
strict lock; `uv run --no-sync ruff check` and `ruff format --check` pass for
the two changed Python files. Normal `uv run` could not resolve pinned Git
dependencies because network access is unavailable, so the existing locked
environment was used without synchronization.
The focused local BasedPyright attempt with that environment could not resolve
`grpc`, protobuf or Pydantic, so it was not treated as typing evidence. The
Registry Bazel target provided executable validation; a dependency-complete
static typing run for this client remains open.

The focused client review also traced the runtime artifacts into Vision's
pipeline registry. Both list and load previously exposed `head_revision_id`,
even though the Registry runtime contract pins `published_revision_id`. A
regression with an unpublished newer head failed on the list result. The client
now returns only the published revision and rejects a load response whose
pipeline or published revision differs from the request. The regression and
both dependent Vision targets, `//platform/vision/tests:test_pipeline_storage`
and `//platform/vision/tests:test_main`, pass with the strict lock.

Review of the same transport boundary found that `RegistryConfig` accepted
HTTPS while `RegistryClient` always created an insecure gRPC channel. A
regression failed before the fix; HTTPS now selects `grpc.aio.secure_channel`
with the platform's default TLS roots, while HTTP retains the existing
insecure channel. The Registry client target passes with the strict lock, and
Ruff check and format pass for both changed files. This is target-level
transport evidence; certificate integration against a live Registry endpoint
was not exercised.

The required local Gazelle commands completed, but their host-specific output
was not kept: the macOS Python manifest updater removed the pre-existing CUDA
and Triton import mappings used by other platforms, and the general Gazelle
pass rewrote unrelated BUILD metadata across the workspace. No Registry
dependency or BUILD declaration changed, so the pre-run manifest and unrelated
BUILD files were preserved. Cross-platform Gazelle conformance remains open.
The Python manifest and Gazelle commands were repeated after the HTTPS
transport and published-revision changes; they again completed without a
Registry BUILD change and produced the same host-specific CUDA/Triton and
repository-wide BUILD drift, which was reverted for files clean before the run.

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

## Frontend verification review

The review covers all eleven files currently present under `front/testing`, the frontend
test targets, the tools TypeScript project, and the `rules_js` coverage patch.
The shared tooling stages an isolated Nuxt workspace, checks Node and Vue types,
and maps Chromium and direct Node profiles to verified Bazel source inputs.

| File | Review record |
| --- | --- |
| `front/testing/browser-profile.ts` | Reviewed source-map trust, coordinate checks, coverage ownership and artifact writing. Converted ordinary declarations to typed arrow bindings. Recombined source-map table validation with its sole caller; the extracted helper had no independent responsibility. `insideVueTemplate` and `checkMappings` each retain CC 10 after responsibility review: their flows are coherent, and splitting them would add indirection without clarifying the mapping contract. |
| `front/testing/browser-profile.test.ts` | Reviewed cases for source identity, malformed maps, emitted zero-hit modules, unresolved inputs and Vue template columns. Converted helpers to arrow bindings and placed `fixtureLcov` before its first use to preserve initialization order. |
| `front/testing/coverage-report.ts` | Reviewed the shared LCOV writer and stable branch identity. Extracted it so Node coverage support no longer imports the browser collector and its Vue/source-map dependencies. |
| `front/testing/browser-test.ts` | Reviewed Playwright fixture lifecycle; coverage stops and writes in `finally`. |
| `front/testing/external-eslint.config.ts` | Reviewed typed parser project, no-inline-config policy and scoped style rules. The arrow-function policy now covers every `front/testing/**/*.ts` file. |
| `front/testing/external-quality.ts` | Reviewed staged-source checks; fixed Prettier handling of Bazel runfile symlinks and kept recursive source discovery aligned with Bazel globs. |
| `front/testing/node-profile.ts` | Reviewed source attestation, wrapper offsets, c8 fallback and LCOV merging; corrected module-range attribution and fallback diagnostic retention. |
| `front/testing/node-profile.test.ts` | Reviewed actual V8 collection and malformed/unsupported-profile cases; added the mixed-profile diagnostic regression. |
| `front/testing/stage.ts` | Reviewed ownership transfer and cleanup after partial staging failures. Converted ordinary declarations to typed arrow bindings. |
| `front/testing/stage.test.ts` | Reviewed missing-app, failed-link, and idempotent-cleanup characterization cases; converted its helper to an arrow binding. |
| `front/testing/type-policy.ts` | Reviewed strict-boundary lint policy and the named arrow-function policy. |

- The [first Bazel regressions](https://app.buildbuddy.io/invocation/0e8f24ce-eeca-4d7d-a051-47e47c07f0cf)
  showed staging lifecycle failures and missing diagnostics for unresolved
  source-map inputs. `68ab2e6db` cleans up failed stages and rejects missing
  applications. `6f207697a` reports unresolved sources while retaining
  verified executable coverage for other inputs. The
  [source-root regressions](https://app.buildbuddy.io/invocation/64324c14-ec0b-4aa7-81e3-c77188ce6bd4)
  confirmed that source-map root metadata must be retained until source
  identity is established. `ed69f19f7` preserves it.
- `9c81c9617` separates source-map coordinate validation, observed and
  never-loaded asset collection, diagnostics, and report writing. Regressions
  verify executed functions, zero-hit points in never-loaded emitted modules,
  and absent coverage for unmeasured assets. `8574c7554` makes branch IDs stable
  from original source coordinates so overlapping Node and Chromium profiles
  can merge without counting the same branch twice.
- The Node collector uses the same pinned AST V8 converter as Vitest for
  directly executed TypeScript. It matches profiles to the Bazel manifest and
  source URL, recognizes Node wrapper offsets, validates V8 ranges, and leaves
  source-mapped or unsupported scripts to Bazel c8. If conversion produces an
  impossible negative branch count, it preserves c8's original LCOV and emits
  a diagnostic. Tests cover executed and missed branch arms, malformed ranges,
  unsupported wrappers in multiple profiles, source-map delegation, excluded
  manifest paths, and ambiguous symlink identities. Review found that Node's
  anonymous module range includes its loader wrapper while named functions
  retain source coordinates; the collector now derives the AST coordinate
  offset from those named functions, with a fallback for files without them.
  A mixed-profile regression also reproduced a source-map fallback erasing an
  earlier useful fallback reason; the collector now retains the first reason.
- The first local macOS run exposed a formatting-check gap: Prettier does not
  follow Bazel's symlinked runfiles when passed directory globs. The tool now
  enumerates the staged TypeScript inputs recursively and checks their resolved
  files. The arrow-binding policy now covers the complete `front/testing`
  TypeScript component, with its ordinary function declarations converted and
  class methods unaffected. The targeted macOS run initially failed on the
  newly enforced declarations; after conversion, all four targets passed again:
  `//front:node_profile_test`, `//front:browser_profile_test`,
  `//front:stage_test` and `//front:typescript_tools_test`, using
  `--lockfile_mode=error`. The broader frontend migration is still pending
  component review.
- The local macOS run at dirty revision `8574c7554` passed
  `//front:node_profile_test`, `//front:browser_profile_test`,
  `//front:stage_test` and `//front:typescript_tools_test` with
  `--lockfile_mode=error`. Bazel used a temporary output root because the
  default cache location is outside this worktree's writable paths. This is
  targeted evidence only; no workspace CRAP collection or full presubmit was
  run for the dirty worktree. After extracting `writeLcov` into the shared
  report module and narrowing `node_coverage_support` to Node dependencies, the
  same four targets passed again locally with the strict lock. The Node merger
  no longer has a build dependency on Vue parsing or browser source mapping.
- The [latest frontend tools run](https://app.buildbuddy.io/invocation/a0321dea-f909-4dc3-959f-ac73893d4272)
  passed seven Bazel targets with `--lockfile_mode=error`, including the Node
  profile regressions, Chromium collector contract, staging, typed ESLint,
  Prettier, TypeScript and Vue TSC checks, including inline and malformed
  source-map contracts. The targeted
  [Bazel LCOV run](https://app.buildbuddy.io/invocation/1102a00e-4888-4eea-aa9c-fd0ddcd314e4)
  passed all three support tests. Its receipt binds the report digest and
  source fingerprint (`796cdfd3…`). Crapper correctly returned nonzero because
  this targeted report contains no evidence for the rest of the workspace. Its
  Frontend testing group has no absent or blocking function evidence:

| Scope | Functions (including declarations) | Measured | Sum of CC | Mean coverage | CRAP < 10 | CRAP 10–30 | CRAP > 30 | Missing |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `front/testing` TypeScript | 56 | 55 | 233 | 85.07% | 48 | 7 | 0 | 0 |

Seven functions still need review; `originalSegment` has the highest score at
19.125. `insideVueTemplate` and `checkMappings` retain cyclomatic complexity
10. Their source-map and Vue-template responsibilities are coherent, so they
remain intact rather than being split for the metric.
This targeted report does not establish a passing workspace CRAP gate. The
global report's missing coverage and blockers remain real until covered by the
full Bazel collection and remediated by component.

The targeted CRAP table above is from the BuildBuddy source fingerprint
`796cdfd3…`, before the local arrow-style conversion and source-map helper
consolidation. It remains historical evidence and does not establish current
function counts or CRAP values. Refresh it during the next coverage milestone.

## MCP mail draft ownership review

The current checkout already resolves the previously inventoried host/plugin
boundary leak. `workspace_contracts.py` imports `DraftInput` from
`galadril_mcp_core.mail_draft`, which is declared in the host-owned
`//platform/mcp:galadril_mcp_core` target. The plugin's compatibility model
module re-exports the same type instead of owning a second wire contract.
Commit `868d6f158` records that ownership move. The contract is immutable,
rejects unknown fields, bounds recipient and attachment payloads, and validates
mailbox syntax and header controls before adapter use. No new correction was
needed; the stale inventory entry is now marked resolved for this boundary.

## Gateway production conformance review

The production review starts from the 140 Rust files under
`services/gateway/src`, including colocated test modules in that inventory.
The review also covers the composition and build declarations used by the
production binary. Changes to tests are scoped to behavior and useful
coverage. The inventory below records only files inspected in this review.

| File | Review and disposition |
| --- | --- |
| `src/domain/evidence.rs` | Reviewed period bounds, selector normalization and the serialized evidence representation. Reuse each owned selector's buffer while trimming. Validation still checks original length and control characters and lowercases email selectors after validating them. |
| `tests/evidence_query.rs` | Added a buffer-identity regression for an owned address with surrounding whitespace. Existing tests retain period validation, address normalization, tenant field rejection and event provenance. |
| `src/application/usecases/evidence.rs` | Mapped the filter, cursor and authorization boundaries. The application validates the filter, binds the cursor to principal and query scope, checks selector permissions, and authorizes each candidate event before ranking. Review of the ranking path and error handling remains open. |
| `src/adapters/outbound/database/search.rs` | Inspected the evidence query path. It obtains a tenant-scoped transaction, binds the tenant explicitly and commits after materializing rows. The remaining queries, pooled connection guarantees and port typing still need review. |
| `src/domain/{directory_label,tenant}.rs`, `src/domain/storage/key.rs` | Inspected the local validation and ownership contracts. Directory labels borrow their normalized input. Tenant identifiers apply a bounded ASCII alphabet. Upload key assembly validates each component and owns its resulting path. Caller and compatibility review remains open. |

The allocation regression failed before implementation because the old
selector normalization replaced the already-owned string buffer. The same
fixture now checks buffer identity as well as normalized content. This
measurement concerns selector allocation only. End-to-end latency and
throughput have not been measured.
[Allocation regression before correction](https://app.buildbuddy.io/invocation/79aa385f-311e-4c0e-974f-4231af05f612)
· [Evidence contracts replay](https://app.buildbuddy.io/invocation/a7b8c784-7a40-4ace-b3c3-1f1b2e5e3af2)
· [Gateway engineering and architecture](https://app.buildbuddy.io/invocation/211a3a4b-7359-4e06-867f-81335a475a40)
· [Gateway recursive CRAP capture](https://app.buildbuddy.io/invocation/71e8baf3-3078-4239-bc0f-18bed41c847c).

The Gateway review remains open. Pending evidence includes the recursive
production CRAP baseline, the audit of intermediate scores, the remaining
production files and the final Rust and workspace gates on BuildBuddy.

The allocation regression passed after the correction, and the initial
Gateway engineering and architecture invocation completed successfully.
The follow-up evidence contract introduces `ValidatedEvidenceFilter` at
`application/ports/search_store.rs`. Its private field prevents construction
without period and selector validation. GraphQL and chat inputs still use
the same input shape. The cursor regression compares serialized bytes
against the previous normalized representation. The PostgreSQL adapter and
its tenant-isolation fixture use the validated type. The search use-case
test double was adjusted to implement the same port contract.

- [Validated type regression before implementation](https://app.buildbuddy.io/invocation/410a0a73-833d-410a-825a-ebc4a1a806c1)
- [Evidence tests after the port change](https://app.buildbuddy.io/invocation/d7dd951b-3427-412c-8a92-6aab4637fff8)
- [Engineering and architecture after the port change](https://app.buildbuddy.io/invocation/ec45bf14-7a6e-4f81-a2fa-cd54f662f06f)

The Evidence test and engineering runs after the port change both completed
successfully. The search adapter now also binds the borrowed 1024-element
embedding as `real[]`; the previous input conversion allocated a vector and
copied 4096 bytes per lookup before SQLx encoded the argument. Both modality
branches retain their SQL and ordering. The regression compares the encoded
arguments byte for byte. The allocation accounting follows directly from
the removed conversion; query latency has not been measured.

- [Search adapter and application tests](https://app.buildbuddy.io/invocation/0b24eb10-a41c-48ea-90bf-3115f65fa720)
- [Engineering and architecture after the embedding change](https://app.buildbuddy.io/invocation/7fc8191d-9952-4f1c-b444-ad4434ab85c9)
- [Initial Gateway Rustdoc](https://app.buildbuddy.io/invocation/750e8275-4dd5-4eff-9356-1d8e0666ce9f)

| Additional file | Review and disposition |
| --- | --- |
| `src/adapters/outbound/database/connection.rs` | Reviewed all production functions. Tenant context is transaction-local. Lifecycle advisory locks retain their owning session across commits. The bounded listener has its own connection and shared drop ownership; reconnect emits resynchronization. Existing contention, notifications, and role/RLS tests are the verification points. No source changes in this pass. |
| `src/adapters/outbound/database/audit.rs` | Reviewed append and bounded reads: tenant is installed and explicit, row conversion propagates errors, newest-first order is stable, and the adapter exposes no mutation of history. Cross-tenant writes and immutability are covered by the connection fixture. No source changes in this pass. |
| `src/adapters/outbound/database/entity_states.rs` | Reviewed both read paths and marked the shared row-decoding contract for correction. Optional fields currently suppress SQLx decoding errors and duplicate the same row conversion. |
| `src/application/ports/entity_state_store.rs` | Reviewed continuation defaults and optional value contracts. The compatibility default rejects nonzero offsets and SQL NULL must remain distinguishable from a failed decode in the adapter. |
| `src/adapters/outbound/database/mod.rs` | Reviewed module declarations and boundaries; declarations only. |
| `src/adapters/outbound/database/bootstrap.rs` | Reviewed debug provisioning through the initial PostgreSQL transaction; AGE and SpiceDB sequencing remains to be reviewed. |

The engineering and architecture run after the borrowed binding and the
initial Rustdoc run completed successfully. The filtered search build
compiled the borrowed binding. Its log exposed an unused SQLx null marker
in the encoding comparison; the test now asserts both arguments are
non-null. The recursive coverage invocation was still running when checked.

The entity-state adapter now decodes both query paths with one row contract.
SQL NULL remains optional and incompatible columns return a decode error.
A regression queries PostgreSQL for a nullable row and an incompatible
column. The queries, bounds, ordering and tenant transactions are unchanged.

- [Entity-state test before the decoder change](https://app.buildbuddy.io/invocation/c4293fb3-5337-4dd2-a011-c6c1f403113f)
- [Entity-state tests after the decoder change](https://app.buildbuddy.io/invocation/19d6ee35-5b7a-47d3-8813-fd3419072c3d)

The remaining debug bootstrap sequence in `src/adapters/outbound/database/bootstrap.rs`
was inspected. It commits PostgreSQL fixtures, seeds the tenant AGE graph,
then establishes tenant and state relations in SpiceDB. Follow-up review
remains open for recovery after a failed optional AGE seed. The causal
adapter and port were inspected in `src/adapters/outbound/database/causal.rs`
and `src/application/ports/causal_store.rs`. Reads install tenant RLS,
restrict to successful runs, and support an exact cache key; the optional
schema check adds a query whose removal depends on the deployment contract.

The first recursive Gateway coverage run executed all 24 targets. The
Gateway binary test passed 349 cases and failed one case before assertions:
Docker could not finish pulling `postgres:18.6-alpine` for the audit
fixture (`bytes remaining on stream`). The 23 other targets passed.
The runner did not publish an attested CRAP report. The retry keeps the full
Gateway target set, resource configuration and lockfile settings.

- [Initial coverage test results](https://app.buildbuddy.io/invocation/c8557bfd-8a5c-462a-a527-22deae52d85f)
- [Complete coverage retry](https://app.buildbuddy.io/invocation/6389d191-9bb1-47c1-8c12-0bd0afc9d086)

The causal application in `src/application/usecases/causal.rs` was reviewed
against the Vision schema and the Gateway release port. Root access,
signed payload scope, exact replay key and receipt hash, and current input
authorization all precede disclosure. Matching the signed target now borrows
its entity suffix and avoids formatting a second target string. The replay
test covers a matching receipt hash paired with an incorrect cache key.
The optional-table lookup in the adapter is still needed for deployments
where the Vision schema has not been installed.

The existing audit isolation fixture now exercises `PgAuditStore::append`
and `PgAuditStore::list` through the real application role. It preserves
the direct database assertions for cross-tenant writes, immutability and
unscoped reads. This addresses an adapter coverage gap in the historical
Gateway report; the current score requires a fresh attested collection.
`src/application/ports/audit_store.rs` was reviewed for the bounded filter
and closed outcome mapping.

- [Causal replay and release tests](https://app.buildbuddy.io/invocation/21ac9664-d3be-4301-b430-55330f3e9369)
- [Audit adapter and RLS test](https://app.buildbuddy.io/invocation/359329ed-36bc-4f8f-ae0a-f9a4a37fb066)

The filtered search test run passed, including the borrowed embedding
encoding comparison. The subsequent warning cleanup checks SQLx's null
markers explicitly.

The Evidence ranking branch in `src/application/usecases/evidence.rs` now
uses the score map to detect duplicate hits, eliminating a second hash
table and one hit-ID clone per accepted hit. It validates all hits before
updating any candidate. The existing ordering, payload fields, result
bounds and live post-ranking authorization are preserved. Added targeted
tests for unknown and duplicate IDs, non-finite scores, and stable ties.
Allocation savings are derived from the removed data structures; ranking
latency has not been measured.

- [Ranking tests before the refactor](https://app.buildbuddy.io/invocation/c9864580-846a-4507-bb11-83f443d19f2f)
- [Ranking tests after the refactor](https://app.buildbuddy.io/invocation/4a1a0c5b-824c-4657-a91d-dac102b639eb)

Reviewed `src/application/ports/relations_store.rs` for the allowable
directional edge signatures and compiled GOL provenance checks. Reviewed the
production paths in `src/adapters/outbound/database/relations_age.rs`.
Queries bind AGE parameters and select only tenant-local traversals, with
bounded depth and output. A follow-up should move edge properties out of
the decoded SQL row: the current path clones an entire edge and then clones
its properties again. Keep structural direction, signature validation and
deduplication ordering intact.

The AGE traversal now moves each decoded edge into its projection and takes
the label and properties from the owned JSON object. The stored edge
identity, direction, structural signature and deduplication order are
unchanged. A regression checks that a nested property retains its original
string buffer. Two deep copies per traversed edge are removed by inspection;
latency has not been measured.

- [AGE buffer regression before the change](https://app.buildbuddy.io/invocation/36c7c0aa-7bc6-4954-8fe8-f7ec72e5bc17)
- [AGE traversal and bind tests after the change](https://app.buildbuddy.io/invocation/d4c9ce1b-2269-47a7-b74e-01b7db69a8e3)

Started reviewing `src/application/usecases/gol/host.rs` with
`authorize_effects`, the highest score in the historical Gateway report.
Its order couples dependency rechecks, monotonic label joins, pinned and
active authorization, write observability and signed provenance. Any
change needs coverage of those observable transitions with the real
archive and authority boundaries. Other worker paths remain under review.

The entity-state regression passed against PostgreSQL on BuildBuddy. It
verified that SQL NULL and a decode error are distinguishable.

Reviewed the worker DTOs in `src/application/usecases/gol/runtime.rs` and
the guard lifecycle in `src/application/usecases/gol/effect_scope.rs`.
Requests carry intent; worker authority and generation pins remain
host-owned. The permit registry bounds live exclusion guards, and an
uncertain result invalidates the calculation before releasing its guard.
The shared invalidation flag and owned mutex guard serve distinct lifetimes.

Field projection in `runtime.rs` now returns borrowed names from the
verified selection or the full proposal. This removes one vector allocation
for each nonempty projection. Existing checks still reject the wrong
operation, missing receipts, duplicates, unknown fields and empty explicit
projections. The test now covers the full-record default alongside a
narrow selection. This is allocation accounting by inspection.

- [Worker transport and projection tests](https://app.buildbuddy.io/invocation/5c095886-d65a-4e9b-a8af-67b1d4e9361e)

The GOL permit registry performs one map lookup to insert or complete a
permit. A completion checks the authenticated tenant and calculation while
holding the same entry, then consumes it. Wrong-tenant and wrong-calculation
completions leave the guard held. The BuildBuddy permit test passed.
The extended audit fixture also passed on BuildBuddy.

Reviewed `src/application/usecases/gol/receipts.rs` for current and
legacy dependency formats, bounded canonical value hashing, deployment-key
ownership, token authentication and lineage. Issuance now encodes the
same payload and HMAC into one preallocated token buffer, removing two
temporary strings. Added an independent HMAC check over the emitted
payload bytes. Existing formats remain necessary for durable receipts.
The dependency snapshot is still cloned on issuance and needs a separate
ownership review before changing the wire representation.

- [Permit scope and lifecycle](https://app.buildbuddy.io/invocation/68d9fa71-fe6e-44f8-b934-f157dffd694b)
- [Audit adapter and RLS proof](https://app.buildbuddy.io/invocation/359329ed-36bc-4f8f-ae0a-f9a4a37fb066)
- [Receipt encoding and compatibility](https://app.buildbuddy.io/invocation/589b9175-5ab4-4feb-bb3e-f4a4621b09f5)

The recursive rerun completed and published verified CRAP, LCOV and receipt
artifacts. The Gateway source report contains 1,586 rows, including
colocated tests. It has 959 measured scores below 10, 305 from 10 through
30, 160 above 30, 17 missing, and 145 not applicable. There are 770
measured rows with zero hits. These are source-report counts; a separate
production-only inventory remains to be reconciled against the test modules.
This snapshot includes the entity-state decoder but predates the later
audit, ranking, AGE and GOL edits.

The largest measured gaps are GOL effect authorization (14,520), chat
tool dispatch (13,806), and Pengolo send and service startup (both 2,970).
The 17 missing mappings are:

- `database/document_index.rs`: `progress`, `enqueue`, `checkpoint`.
- `outbound/scribe.rs`: `plugin_ontologies`, `chatgpt_operation`,
  `document_operation`.
- `ports/data_inspector.rs`: `as_ident`.
- `usecases/workspace_mail.rs`: `workspace_save_draft`, `attach_workspace_files`.
- `usecases/workspace_tools.rs`: `authorize_conversation_mcp`,
  `invoke_workspace_grant`, `execute_workspace`, `workspace_operation`,
  `workspace_document`, `authorize_workspace_compiler`,
  `workspace_email_delivery`, `workspace_public_origin`.

Search adapter results direct the next coverage work. The evidence query
scored 19.26 with 66.67% coverage; its success, filtering and tenant
isolation are covered and provider and decode failures remain open.
Event pagination scored 210 at zero coverage. The PostgreSQL fixture now
exercises all three supported filter combinations, temporal ordering,
continuation, exhaustion and the missing-filter error. Embedding
pagination scored 156 at zero coverage. The SQLx bind comparison covers
wire encoding; a real nearest-neighbor query is still needed for the score.

Causal replay, Evidence ranking, and receipt encoding passed in their
respective targeted invocations. These results cover the named lots.

- [Attested Gateway coverage and CRAP](https://app.buildbuddy.io/invocation/6389d191-9bb1-47c1-8c12-0bd0afc9d086)
- [PostgreSQL event-paging regression](https://app.buildbuddy.io/invocation/da82847b-1747-42e2-bbe8-4c19985deaef)
- [Rustfmt and strict Clippy for modified Gateway targets](https://app.buildbuddy.io/invocation/028d79d1-6ad0-4efe-acb7-fdee7702ea50)

The worker transport and projection tests passed on BuildBuddy. The
embedding query now propagates incompatible PostgreSQL ID types while
preserving the optional SQL representation. A pgvector integration
fixture uses the repository's database image and application role. It
covers both query branches, nearest-neighbor order, offset, tenant
isolation and a deliberately incompatible fixture column. The pre-change
and post-change invocations are pending.

The strict Rust check reported ten unchecked test-fixture accesses in
`database/pengolo.rs`, `usecases/pengolo/mcp.rs`,
`authentication/federation.rs` and `domain/pengolo.rs`. These fixture
mutations now use checked access and retain their original cases. This
touches test code only; production review of those files remains open.
The strict configuration is unchanged.

- [Worker projection tests passed](https://app.buildbuddy.io/invocation/5c095886-d65a-4e9b-a8af-67b1d4e9361e)
- [pgvector regression before the fix](https://app.buildbuddy.io/invocation/fa868375-65cb-4c99-9efd-cfde50a9e8ae)
- [pgvector regression after the fix](https://app.buildbuddy.io/invocation/4103e621-9536-4d11-9653-ce265db83f80)
- [Strict Rust retry](https://app.buildbuddy.io/invocation/4394ed24-8a71-44c7-abcd-c81455318d49)

Both vector search queries now use creation time, newest first, to break
ties between equal-distance versions of the same ID. The Vision table
key is tenant, ID and creation time, so the resulting order is total
within a tenant for a fixed snapshot. The SQL still uses L2 distance and
an offset; writes between requests can move rows between pages. The
pgvector fixture now includes two versions with the same ID and vector.

The Vision DDL uses a cosine operator class, while this API exposes L2
distance. Preserving that API contract leaves query-plan and throughput
measurement open. No index performance improvement is claimed.

The state, event, and causal ordering contracts were compared with the
Vision PostgreSQL keys. Event search already includes its distinguishing
timestamp and ID. Entity-state pagination lacks the event ID tie
breaker, and latest causal lookup lacks a key when creation times tie.

- [Vector tied-version test before ordering change](https://app.buildbuddy.io/invocation/a8723d7d-4d01-45b1-b92c-be299c215d80)
- [Vector tied-version test after ordering change](https://app.buildbuddy.io/invocation/3139694f-8cd0-4bef-9f52-6ecbbedf86d8)

Both entity-state queries now retain their existing sort preferences and
use the Vision event ID as the final tie breaker. The PostgreSQL fixture
stores two states with identical time, entity and type in reverse event
order. It exercises both search paths, continuation, exhaustion and tenant
RLS with the application role.

The strict Rust check passed after fixture corrections. The AGE suite also
passed, including the owned edge buffer and PostgreSQL bind tests. The
newer pagination changes still require their own verification.

- [Entity-state pagination before ordering change](https://app.buildbuddy.io/invocation/e9dad1e6-70e2-47e9-9b72-3253d08b9617)
- [Entity-state pagination after ordering change](https://app.buildbuddy.io/invocation/4826d3ca-d3fe-4736-9a21-1ecf58f16f64)
- [Strict Rust and fixture corrections passed](https://app.buildbuddy.io/invocation/4394ed24-8a71-44c7-abcd-c81455318d49)
- [AGE traversal, ownership and protocol checks passed](https://app.buildbuddy.io/invocation/d4c9ce1b-2269-47a7-b74e-01b7db69a8e3)

Causal lookup now orders successful runs by creation time and then
cache key within the tenant. The query names the same public table as the
optional-schema probe and delegates row decoding to SQLx. The
PostgreSQL regression covers a missing Vision schema, tied timestamps,
exact replay, and exclusion of failed, other-target and foreign-tenant
runs. For equal times, the lexical cache key is a deterministic tie
breaker; it does not represent a newer computation.

- [Causal lookup before the ordering change](https://app.buildbuddy.io/invocation/0c940b0d-eba3-4c35-9cc9-1a662cb527fe)
- [Causal lookup after the ordering change](https://app.buildbuddy.io/invocation/b02e8f64-920f-465a-8ee0-476145558cba)

Reviewed and removed `src/application/ports/data_inspector.rs`. No
module declaration, caller, adapter, or Bazel target references it.
Its test belonged to the uncompiled file. The report's `as_ident`
entry therefore came from source discovery of an obsolete port.

Cross-checked the 16 remaining missing functions against the attested
LCOV. The Scribe and document-index files contain line points in
neighboring functions, but none within the six flagged spans. The
document-index integration fixture already calls `progress`,
`enqueue` and `checkpoint`; this is an instrumentation gap, and
additional calls alone will not explain it. `workspace_tools.rs` and
`workspace_mail.rs` have empty source records. Their functions are
wired to production chat-tool routes. They still need executable
coverage and instrumentation verification. Missing records remain
open under the existing gate.

- [Compilation and architecture after orphaned port removal](https://app.buildbuddy.io/invocation/99e24c19-f902-454e-ab3e-5e3382e7f115)

Reviewed Scribe endpoint construction, catalog requests, internal POST
operations and stream framing in `src/adapters/outbound/scribe.rs`.
The adapter now retains its validated base URL and appends route suffixes
directly. Document inference previously removed every trailing `/runs`
segment from the run URL, which could discard a legitimate deployment
prefix. All HTTP methods, operation timeouts, redirect policy and
response bounds remain unchanged. The test checks a deployment prefix
containing reserved route names and rejects credentials, queries,
fragments and non-HTTP schemes.

The plugin catalog, account and document POST methods still need direct
transport coverage for the missing CRAP mappings. The existing catalog
and stream tests cover separate parts of the adapter.

- [Scribe adapter tests](https://app.buildbuddy.io/invocation/85405c96-acf1-418d-ae03-7509f76af040)

Scribe account, inference, catalog and validation responses now share the
same bounded HTTP-body reader. The reader rejects an oversized known
length before allocating the body buffer and checks the accumulated byte
count for streaming responses. Endpoint-specific caps and timeouts are
retained. The HTTP regression accepts a chunked body exactly at the limit
and rejects it one byte above the configured limit. This exercises the
common reader; direct transport coverage of the three named methods still
needs to be measured.

PostgreSQL event pagination and the first pgvector decoding correction
passed on BuildBuddy. Gateway engineering and architecture also passed
after orphaned port removal. The newer tie-breaking and Scribe changes
have separate validations.

- [Bounded Scribe HTTP response tests](https://app.buildbuddy.io/invocation/08a9d8aa-408f-4d7d-96ee-5da536ed4a8f)
- [Engineering and architecture after Scribe changes](https://app.buildbuddy.io/invocation/0e50152c-c81a-41d7-aafa-12df2071f95d)

Scribe now holds the capability registry used for generation delegation
instead of the complete ChatTools application. The same registry owns
issuance, revocation and active leases. The transport fixture uses the
normal Scribe constructor and exercises ontology inventory, account and
document routes over HTTP under a base prefix ending in `/runs`.
[Direct Scribe transport tests](https://app.buildbuddy.io/invocation/e1db3b11-7110-46e8-8040-3b645826135b).

### Gateway PostgreSQL ordering and execution plans

The transverse audit has identified ordered reads in audit, causal,
conversations, document index, entity states, IAM, Pengolo, search and
SSO, plus capped maintenance reads in connection and Pengolo and the
unique-key user directory lookup. Follow-up review will reconcile each
query's ordering with the primary or unique key and cursor payload.

Document retrieval has bounded candidate queries ordered by lexical
score or vector distance alone. Their candidate membership can differ
at a tied cutoff; adding secondary ordering requires measuring its effect
on BM25 and DiskANN access. The Vision embedding HNSW definition uses
`vector_cosine_ops`, while Gateway nearest-embedding search uses L2
`<->`. The DDL confirms the operator mismatch; index choice and runtime
cost still require execution-plan evidence. Maintenance batches without
cursor semantics need a separate check for ordering and forward progress.

The attested snapshot was classified using Rust syntax and enclosing
`cfg(test)` or test attributes. Report rows were matched by file and
function name, using source position to resolve shared names. The
deployment source counts include the uncompiled port subsequently removed.

| Scope | Rows | Below 10 | 10 through 30 | Above 30 | Missing | N/A |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Production source | 1546 | 926 | 300 | 159 | 17 | 144 |
| Colocated tests | 40 | 33 | 5 | 1 | 0 | 1 |

The vector fixture now records `EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON)`
for the previous and current no-modality query on the same tenant data,
query vector, limit and offset. It includes a cosine HNSW index, matching
Vision's operator class, and 1,024 synthetic vectors in addition to the
functional fixture rows. The paired run provides index and buffer
evidence for this fixture. It does not substitute for production-size
throughput measurements or the modality plan.

- [Paired pgvector plans on BuildBuddy](https://app.buildbuddy.io/invocation/5732a596-cd65-487f-a9c2-b31711133b3e)

Pengolo object cleanup now orders equal deadlines by kind, ID and
temporary status, completing the tenant-local retention key before
applying the batch limit. The retention fixture covers equal deadlines
for both storage scopes and retains the renewal and isolation checks.
The causal selection regression passed on BuildBuddy.

Reviewed and removed orphaned `domain/database/mod.rs` and
`domain/database/sink.rs`. Gateway's domain module and build targets did
not reference these files, and no caller used the sink descriptor.
Reviewed the generic application pagination port and storage module
declaration. The page carries the opaque continuation supplied by each
use case; the storage module declares the upload key domain only.

- [Pengolo retention ordering](https://app.buildbuddy.io/invocation/e40cf3dc-d567-4aba-ab12-fc152a620b70)
- [Causal selection passed](https://app.buildbuddy.io/invocation/b02e8f64-920f-465a-8ee0-476145558cba)
- [Strict Rust validation of the current lot](https://app.buildbuddy.io/invocation/e397be1c-420c-4ef9-9dac-440986d253f7)

Reviewed global search continuation in `application/usecases/search.rs`.
Search phases now use a closed type. Empty or exhausted sources advance
through explicit states, events, and embeddings; there is no serializable
completion sentinel. Existing numeric cursor values are preserved.
The regression inspects a real continuation and rejects phase 3 at
deserialization. Tenant, actor and filter binding and live hit
authorization remain in place. The scan budget and the semantics of
offset pagination on a changing table are unchanged.

Reviewed Pengolo listing and generation event cursors in
`adapters/outbound/database/pengolo.rs`. Within the fixed tenant and kind,
`(updated_at, id)` provides a total order and the continuation predicate
uses the same tuple. The cursor identifies a live anchor row; deleting
that row prevents continuation today. Generation events order by their
unique sequence within the generation scope.

- [Global search cursor and authorization checks](https://app.buildbuddy.io/invocation/def296d9-b803-435c-9fc5-033f71f44b3a)

Document retrieval now uses the unit's tenant-local key after lexical
score or distance. Fact candidates also use their ordinal. Expansion
keeps its priority and score ordering and completes the unit key with
revision before applying the limit. The PostgreSQL fixture adds 65 tied
passages in reverse key order and asserts the exact lexical and dense
cutoffs on the plain PostgreSQL fallback. BM25 and DiskANN execution
plans are still unverified. In particular, a deterministic secondary
sort can change the plan selected for an index-backed top-k query.

The job claim already orders by due time and source ID within the tenant.
Checkpoint reload is scoped to one source and revision, where ordinal
is unique. The graph queries select distinct JSON values and sort on
the selected value itself, so ties between identical values cannot
affect the cutoff.

- [Document index tie and cutoff tests](https://app.buildbuddy.io/invocation/42e9066c-cb0e-44b2-aebf-a56b75b16ffd)

Reviewed the document query parsing, mode and visibility transitions in
`domain/document_retrieval.rs` and their use in
`application/usecases/documents.rs` and `application/usecases/pengolo.rs`.
Search now borrows its validated request for normal indexing and copies
the query and filters only when explicit semantic search needs a lexical
fallback. The test verifies identity of the borrowed request and
preservation of the original mode. Private projects still force lexical
search and disable graph enrichment; the two assignments now form one
domain transition. The complete review of document orchestration,
ranking and private workspace boundaries remains open.

- [Document retrieval domain tests](https://app.buildbuddy.io/invocation/088995e7-e632-4f58-b7c0-0a019dec8062)

The document retrieval port now accepts only a validated `SearchInput`.
Its decoded parameters are stored privately and exposed by shared reference.
Direct Serde deserialization and the explicit parser both enforce the
same limit, scope, MIME, threshold and date rules. The two policy
transitions remain explicit and preserve these invariants. The regression
checks that direct deserialization cannot bypass the former parse-only
checks. Workspace and storage callers consume the same validated value.

- [Validated document input tests](https://app.buildbuddy.io/invocation/8726293f-37b0-473c-9284-8ac4ec02a1d5)
- [Gateway engineering and architecture](https://app.buildbuddy.io/invocation/dc294be1-8e2d-45f0-8fe9-1563201cf959)

The paired pgvector test passed. Both no-modality plans on the fixture
used `Seq Scan → Result → top-N heapsort → Limit` with 3,436 shared-buffer
hits and zero reads. The HNSW cosine index was unused in both. The
single observed execution times were 4.072 ms before and 4.696 ms after
adding the time tie breaker. This sample establishes the plan and
buffer behavior on the fixture, and leaves throughput and production
performance unresolved. The modality and document ANN plans remain open.

Reviewed redaction request and result validation in
`domain/redaction.rs` and the two publication paths in
`application/usecases/pengolo/redaction.rs`. Attached artifact
publication now keeps the bytes decoded during native validation and
moves them into storage. The former path decoded and allocated the
same result twice. Identity and generation checks remain before
publication. The native HTTP path still returns the encoded result.
Reviewed `domain/chatgpt.rs` for tenant-bound account hashing and the
loopback callback contract; no source changes in that file.

- [Measured pgvector plan comparison](https://app.buildbuddy.io/invocation/5732a596-cd65-487f-a9c2-b31711133b3e)
- [Redaction contracts and Gateway compilation](https://app.buildbuddy.io/invocation/bc9ce907-5e3b-4467-bf81-e945d475e561)

The personal callback in `domain/chatgpt.rs` now stores only a validated
socket address. The browser redirect derives its port from that address
and always uses loopback. Startup no longer clones a stored redirect.
The existing policy test now covers the listener address and the browser
URL together for loopback and wildcard binds. The tenant-bound owner
digest remains unchanged.

BuildBuddy passed direct Scribe transport, Gateway architecture after
document input encapsulation, entity-state continuation, and Pengolo
retention ordering.

- [Callback configuration and account ownership](https://app.buildbuddy.io/invocation/cdcd405c-8382-424a-8066-6b5907bb6844)
- [Scribe HTTP transport passed](https://app.buildbuddy.io/invocation/e1db3b11-7110-46e8-8040-3b645826135b)
- [Entity-state pagination passed](https://app.buildbuddy.io/invocation/4826d3ca-d3fe-4736-9a21-1ecf58f16f64)
- [Pengolo retention passed](https://app.buildbuddy.io/invocation/e40cf3dc-d567-4aba-ab12-fc152a620b70)

Maintenance inventories in `adapters/outbound/database/connection.rs`
now choose tenants by their earliest eligible job or expired object, with
tenant ID as the final tie breaker. Indexing uses the later of job due
time and lease expiry to determine eligibility priority. Each query uses
one statement timestamp and preserves the existing caps and maintenance
RLS settings. The regression inserts deadlines in a different order
from the desired result and checks both inventories. Query-plan cost of
the grouping at production cardinalities remains unmeasured.

BuildBuddy passed the redaction contract tests and strict compilation
of the Gateway binary with decoded result reuse.

- [Deterministic maintenance inventory tests](https://app.buildbuddy.io/invocation/e86cc97c-2750-4660-a1e3-08b4286560e1)
- [Redaction and Gateway strict compilation passed](https://app.buildbuddy.io/invocation/bc9ce907-5e3b-4467-bf81-e945d475e561)

Pengolo's capped lease expiry and record expiry queries now order each
storage scope by its earliest deadline, then by the remaining key fields.
Both bind the tenant explicitly while retaining RLS. Record expiry
filters to handled kinds before applying the cap. The PostgreSQL retention
fixture exercises explicit oldest-first ordering and a tie; direct
coverage of the tied lease cutoff and plan cost remain open.

BuildBuddy passed the 65-passage cutoff test for document retrieval and
the typed global search cursor test. Those runs cover their functional
contracts; the indexed BM25 and DiskANN plans remain open.

- [Pengolo expiry ordering](https://app.buildbuddy.io/invocation/ff399493-eeff-4a12-98d3-0cad4c3033b0)
- [Document candidate cutoff passed](https://app.buildbuddy.io/invocation/42e9066c-cb0e-44b2-aebf-a56b75b16ffd)
- [Global search cursor passed](https://app.buildbuddy.io/invocation/def296d9-b803-435c-9fc5-033f71f44b3a)

GOL effect authorization now keeps the positions of the checked root
accesses for receipt issuance, avoiding a deep access clone per effect.
Root positions follow request order and remain valid when observation
checks append to the list. Signing borrows the exact checked target and
instance. The order of authorization, information-flow joins and receipt
release is unchanged. Allocation savings are derived from the removed
clone. The targeted host suite covers adjacent contracts; the complete
effect path still needs direct integration coverage and CRAP measurement.

- [GOL host, permit and receipt tests](https://app.buildbuddy.io/invocation/3293ea63-e54b-497f-b227-62a70813f8d9)

GOL receipt issuance now borrows the dependency set from the checked
scope. Verification still owns its recovered set for subsequent checks
and re-admission. Both paths use the same receipt layout and grouped
serialization. This removes one tree clone and its owned dependency
strings per receipt, with a scope limit of 4,096 dependencies. The
large grouped fixture now also inspects version 4 and its 37 wire
groups. Timing and allocation-call counts were not benchmarked.

- [Borrowed dependency serialization and legacy receipt tests](https://app.buildbuddy.io/invocation/b34bddbd-b56d-4ec2-a34e-f048f58b5d01)
