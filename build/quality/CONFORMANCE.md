# Component conformance

Review every tracked proprietary Rust, Kotlin, Java, Python, TypeScript and Vue source,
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
Crapper for workspace measurements at significant milestones. Check the
[Kotlin JVM reports](kotlin/README.md#reading-measurements) alongside LCOV
for source mapping, CRAP and mutations. Run the complete
presubmit before the conformance pull request.

## Continuation from merged main

The current review starts from `5a023f5b879148203c5ae2647e96e51d3f3610bf`,
which includes PR #194. Earlier reviews remain evidence for their stated paths
and revisions. Compare subsequent changes before reopening a reviewed scope.
Current baseline collections use the merged source and `--lockfile_mode=error`.

- [Strict BasedPyright baseline](https://app.buildbuddy.io/invocation/e4e92372-9b20-452f-91cc-afc365feefcf)
- [Canonical coverage and strict CRAP baseline](https://app.buildbuddy.io/invocation/dcca8fb9-b09b-41e7-92ef-7c8d32131614)
- [GitHub CI on merged main](https://github.com/Aeluin-Technologies/Galadril/actions/runs/47164369205)

BasedPyright analyzed 543 files and reported 4,358 errors. The classification
counts 1,617 production errors, 2,448 test errors and 293 in tools and
examples. The coverage lane passed 295 tests with cache reuse. Its verified
LCOV records 7,705 of 8,447 function entries. The strict metric report counts
511 scores above 30, 1,151 in the review band and 379 missing measurements.
The source and LCOV digests are recorded in the BuildBuddy receipt.

The workflow calls the strict `python` and `crap` commands. The temporary
advisory commands have been removed from the quality CLI. The gate tests
reject the retired commands and verify that high CRAP scores and missing
measurements each block the run. Intermediate scores still produce review
warnings. On the changed workflow's commands, both the strict Python and
CRAP executions returned exit 1 on existing findings. Coverage returned
exit 0 on the CRAP execution.

- [Strict quality gate tests](https://app.buildbuddy.io/invocation/1022fc24-cb66-439f-b930-4d24ab8a64f5)
- [Blocking BasedPyright command](https://app.buildbuddy.io/invocation/0d17414d-cb0c-4877-89a8-fa077a6a5c6f)
- [Blocking CRAP command after CI restoration](https://app.buildbuddy.io/invocation/d096d6f7-4e1f-46b7-8432-6754b2cfafb6)

### Consolidation and CI policy

The final integration stops new Python typing remediation. GitHub CI reports
strict BasedPyright source diagnostics as warnings and uploads the complete
JSON report. Ruff and analyzer execution, configuration and report failures
still block CI. All existing thresholds and checks for CRAP, missing coverage
evidence, architecture, Rust, frontend and tests remain blocking.

The last complete single-run Linux presubmit before consolidation passed
340/340 tests. Coverage of the later `9981091af` checkpoint returned 328 passes
out of 329 targets, with the E2E support target failing. Its partial report
contains 330 blocking CRAP scores, 1,132 review warnings and 430 unmeasured
functions. The last comparable typing report on that checkpoint contains 371
diagnostics from 577 files. The published branch requires its own CI verdict.
[Presubmit](https://app.buildbuddy.io/invocation/66000fff-4764-4851-919a-3d5236cdc3ca) ·
[Partial coverage](https://app.buildbuddy.io/invocation/8eff10fe-ea49-4a5b-81a7-8c16ecd25c83) ·
[Typing](https://app.buildbuddy.io/invocation/b5d3d82c-320c-4f79-9079-364c15381247).

Additional integrated work covers Gateway GraphQL tenant isolation and startup
diagnostics, Scribe cancellation and OCR result validation, retry of incomplete
document extraction, and Dashboard recovery after permission import failure.
Both AWS lockfiles were regenerated on Linux. Compiler, Registry and Intake
transport tests and the Rust engineering checks pass on the dependency lot.
[Dependency qualification](https://app.buildbuddy.io/invocation/aff59901-4e63-4858-84f2-8b469737c952).

The individual comparisons elsewhere in this file retain their stated source
identities. Work interrupted by the agent quota before completion remains in
its original local worktree. The older findings for Tectonic's ZIP branch
and libSQL's rustls-webpki branch remain open.

The consolidated release test fixture now includes the required expiration
claim and compares the issued value from the login result. On `359920270`,
the complete E2E support target and all 335 targets selected by workspace
coverage pass. The coverage receipt records Bazel 9.3.0 and exit 0. The CRAP
gate returned exit 1 with 312 scores above 30, 1,148 review warnings, and 266
unmeasured functions. The largest unmeasured groups are E2E and other tests
(104), platform (64), frontend (31), and service code (31).
[Support test](https://app.buildbuddy.io/invocation/22349827-eb62-49fc-8ddc-b33ae5585a47) ·
[Workspace coverage and CRAP](https://app.buildbuddy.io/invocation/de77c08c-d87a-4808-86cf-cd2ac1fcb175).

| Largest residual CRAP scores | Score |
| --- | ---: |
| Dashboard `usePermissions` | 3,703.81 |
| Dashboard `useCommandBarLogic` | 2,793.93 |
| Dashboard `useAdministration` | 2,556.09 |
| Gateway `dispatch_tool` | 2,401.87 |
| Gateway `authorize_effects` | 1,963.03 |

On the initial published revision `7c7164b66`, the advisory Python gate and
Ruff passed. The full strict report contains 175 diagnostics across 583
analyzed files. Rust formatting, Clippy, compilation, Rustdoc, the intentional
Rust violation controls and the frontend gates passed. The architecture gate
reported eight outward adapter imports in Gateway's ChatTools test code.
[Python](https://app.buildbuddy.io/invocation/753ed1dd-6e24-4f4a-9e4a-02d7d6ada155) ·
[Rust](https://app.buildbuddy.io/invocation/947442cf-70cd-4aae-8345-977c0f237610) ·
[Rustdoc](https://app.buildbuddy.io/invocation/02bba1c0-bab0-4a39-a03d-b75aa031aeec) ·
[Frontend](https://app.buildbuddy.io/invocation/85aa646b-1801-46a8-9b27-f8a35dc5722a) ·
[Architecture](https://app.buildbuddy.io/invocation/917278e4-453a-4b4a-b8a4-9640f60c908b).

GitHub Actions confirms the same source fingerprint, 312 blocking scores and
266 unmeasured functions. Its Python step passes with 175 BasedPyright
diagnostics and the full report uploaded. Architecture and CRAP account for
the observed engineering and coverage failures. The database image,
compilation, Ruff, Rustfmt, Clippy, Rustdoc and negative Rust controls pass.
[GitHub CI](https://github.com/Aeluin-Technologies/Galadril/actions/runs/47539122520) ·
[GitHub coverage artifact](https://github.com/Aeluin-Technologies/Galadril/actions/runs/47539122520/artifacts/15941276037).

#### Advisory CRAP scores in CI

GitHub CI now annotates scores above 30 as warnings and keeps the full report.
Missing measurements, invalid receipts and failures during collection still
block the coverage job. Older results below show the policy used when those
runs took place. Local `crap` remains strict by default.

The first advisory run completed coverage with exit 0. Its 308 scores
above 30 are warnings, and 268 missing measurements keep the gate red.
[Advisory coverage](https://app.buildbuddy.io/invocation/03dc5d57-bf49-47c9-b2e2-c7f4ec2b815c).

An earlier presubmit reported all 352 tests passing, but Bazel rejected two
actions that produced identical bytecode paths for the authorization test
entry point. The live Docker target now owns that output. The lightweight
contract target uses the same source and retains its pytest selection.
[Presubmit diagnostic](https://app.buildbuddy.io/invocation/d588484a-d306-4e5b-9273-5a256a0218c1) ·
[Joint replay](https://app.buildbuddy.io/invocation/83b23f99-c859-4eba-8fe6-b7ca2fa69386).

#### Targeted follow-up on high-CRAP paths

The command palette obtains upload tickets through the Dashboard's same-origin
GraphQL route. The initiating view owns the request and aborts it on dismissal
or access invalidation. The published baseline timed out without a staging
response. Five instrumented Chromium scenarios now pass. In that scoped
collection the upload ticket parser scores 8.51, the upload controller 15.69,
and the palette orchestrator 1,065.28. The latter remains above 30.
[Baseline](https://app.buildbuddy.io/invocation/b00d7d59-b362-42a9-bfee-95fa49b8b0d4) ·
[Chromium coverage](https://app.buildbuddy.io/invocation/769ec16b-afd5-430d-a947-66a90f8dc8b6).

The access map clears the previous resource and permission when selecting a new
subject. Keyboard navigation through the role and membership edges previously
left the role's document selected in the next person's form. The regression
and the existing keyboard flow now pass. ChatTools constructs its real
PostgreSQL test adapters at the Gateway composition boundary. The architecture
gate passes on the combined candidate.
[Permission regression](https://app.buildbuddy.io/invocation/cd3caf7c-43f6-490a-9592-c2491f379b76) ·
[Permission fix](https://app.buildbuddy.io/invocation/a8c08196-429b-4ef2-9511-c0d6588d7516) ·
[Architecture](https://app.buildbuddy.io/invocation/acb07d51-ca41-45ac-a268-ae3baf5c8ffb).

The canonical post-fix collection completed with coverage exit 0 and CRAP
exit 1. It reports 308 blocking scores, 1,152 review warnings and 268
unmeasured functions. The two new missing measurements are the Chromium
helpers `openPalette` and `startDashboard`. In the comparable workspace
collection, `useCommandBarLogic` moved from 2,793.93 to 1,103.45 and
`usePermissions` from 3,703.81 to 3,338.58. Both remain blocking. The strict
Python report still contains 175 diagnostics. The published GitHub engineering
checks and image validation pass.
[Canonical coverage](https://app.buildbuddy.io/invocation/1c386905-7d8e-4fca-bba8-e254a23f072c) ·
[Python report](https://app.buildbuddy.io/invocation/d32642c7-b64d-4e0b-af8f-76490aee5d15) ·
[GitHub CI](https://github.com/Aeluin-Technologies/Galadril/actions/runs/47540986467).

### Documentation gates and scope

The workspace Rust engineering configuration denies `missing_errors_doc`,
`missing_panics_doc`, and `missing_safety_doc`. CI applies the Clippy aspect
to the Rust libraries, binaries, and tests selected from `//...`. The negative
control [failed before activation](https://app.buildbuddy.io/invocation/f66f1666-dbaa-480b-b1e3-dbc5af222aca)
and [verified all three diagnostics after activation](https://app.buildbuddy.io/invocation/6c423daf-912f-4f6b-ad68-aeaf218c60f1).

The [CI scope audit](https://app.buildbuddy.io/invocation/3c1fa0ae-44f3-423c-97f0-5b1db1c208bf)
found 85 targets covering 311 of the 317 tracked Rust files directly through
`srcs`. Registry's `tests/support/grpc_status.rs` is a `compile_data` input
compiled via a `#[path]` module in `//platform/registry:registry_test`. Four
intentional failures run through the gate's negative controls. The remaining
file is `platform/ontology/rust/proofs/ifc.rs`, which uses Verus syntax and
has a dedicated verifier target. The shared executable IFC kernel is an
ordinary Rust source checked by Clippy.

FlatBuffers, Registry RPC and document compiler RPC bindings have narrow
expectations on the generated modules. All handwritten modules remain
subject to the documentation lints. The initial
[Ontology report](https://app.buildbuddy.io/invocation/7da34912-7ab5-4cf4-b390-5840a42464ba)
recorded 60 unique missing `# Errors` sections across 11 authored files. The
[intermediate comparison](https://app.buildbuddy.io/invocation/f9596dc6-8a4a-4583-b843-61ca735b1eba)
resolved all 36 in `archive/{reader,writer}.rs`,
`authorization/{computation,decision,execution}.rs`, `export.rs`,
`export/{describe,source}.rs`, and `validation.rs`. The final comparison
resolves the remaining 24 in `archive/remote.rs` and
`archive/remote/publication.rs`. The
[consolidated Ontology Clippy run](https://app.buildbuddy.io/invocation/0d387d50-47cf-4e8c-9b4c-e0b7711de0fc)
passes. The [generated FlatBuffers target](https://app.buildbuddy.io/invocation/05e7e34c-8511-4ce3-8fa3-6b6050c8b539)
passes with the generated-module expectations. The
[document compiler contract tests](https://app.buildbuddy.io/invocation/588e4249-9aad-4c27-8033-cc4fde339425)
pass after documenting its archive and template APIs in `archive.rs` and
`domain.rs` and applying the generated-module expectation in `lib.rs`.

Ontology archive, export, invariant and IFC tests pass. The Docker suite
fails its snapshot and retirement scenario with `Remote title unavailable
(live: true)`. The same test reports the same failure on the unchanged
base. [Consolidated tests](https://app.buildbuddy.io/invocation/90225fb7-b38d-41aa-9c81-0ae81a3d9658),
[baseline reproduction](https://app.buildbuddy.io/invocation/1649aa34-b424-4881-801a-27070818c71c).

Registry's `authoring.rs`, `authoring_service.rs`, `composition.rs` and
`deployment_file.rs` resolve their 13 missing error contracts. The
`domain.rs`, `gol.rs`, `gol_service.rs`, `grpc.rs`, `semantics.rs` and
`storage.rs` follow-up resolves the other 41 authored diagnostics and
documents three Tokio runtime preconditions under `# Panics`.
[Clippy comparison](https://app.buildbuddy.io/invocation/ae24c8bf-e668-4e34-82d6-f5064038a004),
[four passing targets](https://app.buildbuddy.io/invocation/81ce9897-6464-4c98-92d5-8c6410f60ec6),
[final Registry Clippy](https://app.buildbuddy.io/invocation/a707a4dd-e6e2-4be4-a614-ac0a4ce3677f),
[final Registry Rustdoc and tests](https://app.buildbuddy.io/invocation/eb43be7f-5e7c-4bb5-a77d-eb198249e81d).

Source-level `forbid` strengthens the documentation lints for the Gateway
application, domain, and outbound modules, the compiler service and worker,
the authored compiler and Registry contracts, and the ontology runtime.
The Gateway crate root also forbids missing safety documentation. Juniper
emits local allowances for error and panic documentation. Pest emits an
allowance that includes safety documentation. Those cases use the common
`deny` level where the generated attributes require it. Intake remains at
the common `deny` level for all three lints. The policy lives at crate roots
or broad authored module roots. Registry groups its authored modules at
the crate boundary and preserves the generated RPC declaration separately.
The [negative control](https://app.buildbuddy.io/invocation/f8f9ab48-51c7-4ac7-b29e-f75bab81d54c)
rejected all three attempted overrides in Gateway, the document compiler
service and library, Registry and Ontology. Intake's test override did not
produce a forbidden-lint error. The compiler's
[supervisor and sandbox policy tests](https://app.buildbuddy.io/invocation/8aa22c11-b0b2-484b-84e6-070329b769ae)
passed after documenting their five error contracts.

The next CI-scope Rustfmt, Clippy, and Rustc run identified 34 distinct
missing `# Errors` sections, 21 in Gateway and 13 in Intake. The follow-up
documents only those contracts, including sources compiled through
standalone Gateway tests. Intake remains at workspace `deny`. The exact
CI selection of 85 Rust targets passes with the strict lockfile, as does
workspace Rustdoc.
[Failing diagnostic run](https://app.buildbuddy.io/invocation/69c63b0e-c1e1-47c7-a924-9740cf656d75),
[passing engineering run](https://app.buildbuddy.io/invocation/72ed71db-45bc-4c00-a6c0-57336dcff9f7),
[Rustdoc](https://app.buildbuddy.io/invocation/93da11ba-1d8e-4720-b23c-60153a5055d7).

### Implementation assignments

The first continuation used three concurrent implementation slots. The
parallel continuation below tracks the newer work. Each slot owns a bounded
set of files in an isolated worktree. The integration owner manages the queue,
shared contracts, lockfiles, workspace CI and this inventory.

| Scope | Implementation lot | State |
| --- | --- | --- |
| Frontend | `front/dashboard` paginated search and its administration tests, with the active palette as a browser consumer. | Integrated. Further frontend lots are queued. |
| Inference | Grounded SAM processor and ONNX tensor contracts, model regression tests, and their direct Bazel declarations. | Integrated. Further model lots are queued. |
| Cross-cutting Python typing | The Amarth lot is integrated. The current lot covers entity reconciliation in Eru `extractor/entity_merger.py` and its tests. | Active |
| Vision | Storage owns candidate resolution in `connectors/postgres/vector.py` and its tests. Compute independently owns the sink preparation flow in `compute/tasks.py` and its tests. | Active |
| Gateway | `application/usecases/documents.rs` indexing state, source validation and job transitions. Search and graph-view coverage remain queued. | Indexing lot integrated. |
| Registry and GOL | `platform/registry/src/gol_service.rs` compilation of published dependencies, with a RustFS archive fixture. | Test and targeted coverage verified. `compilation_sources` remains blocking. |
| MCP and plugins | The IMAP transport lot is integrated. Continue typing the first-party Python utils service boundary and reuse verified MCP core evidence. | Ready |
| Scribe and Pengolo | `galadril_scribe/runtime.py` evidence prefetch phase and its runtime tests, following the document tools and sandbox transport lots. Remaining generation phases are queued. | Prefetch lot integrated. |

Every handoff identifies the reviewed files, patch, before-and-after
diagnostics, and targeted BuildBuddy evidence. Consumers and consolidated
gates are verified from the integration checkout.

### First integrated fixes

| Paths | Review and correction | Targeted evidence |
| --- | --- | --- |
| `platform/vision/src/galadril_vision/streaming/app.py`, `platform/vision/tests/streaming/test_faststream_app.py` | Start the CPU authorization outbox after the Kafka broker connects. Drain it before broker shutdown and retain cleanup on exceptional exits. | [Startup regression before the fix](https://app.buildbuddy.io/invocation/5146f9b3-9d53-4d5d-a16a-5d51c963007c), [streaming tests](https://app.buildbuddy.io/invocation/5ff2f5e0-6988-41af-ab38-0c1a7911a23d). |
| `services/gateway/src/application/usecases/chat_tools.rs`, `services/gateway/src/application/usecases/mcp_delegation.rs` | Derive the advertised MCP expiration from the grant actually issued, including reuse of a shorter-lived grant. A grant with less than one whole second remaining cannot be advertised. | [HTTP regression before the fix](https://app.buildbuddy.io/invocation/a3d08e72-50f8-4b79-84b6-c43c34fe30ef), [HTTP regression after the fix](https://app.buildbuddy.io/invocation/a6c0cdef-7219-440b-b37a-316b3b4b98b9), [workspace and delegation tests](https://app.buildbuddy.io/invocation/e36a03eb-5219-4972-ab7a-9a581447170d). |
| `services/mcp/src/galadril_mcp_service/package_plugin.py`, `providers/workspace.py`, `providers/response.py`, `services/mcp/tests/test_workspace.py` | Validate required plugin metadata before replacing the output archive. Enforce the upstream response size limit while consuming the stream and give callers typed response content. The provider paths are relative to the service's Python package. | [Provider regressions before the fix](https://app.buildbuddy.io/invocation/fb41bb30-39ba-44b3-80e4-dbaeace87cca), [workspace tests after the fix](https://app.buildbuddy.io/invocation/c33c1776-35aa-4e07-b98d-e6b3f7b185f7). |

The [first consolidated BuildBuddy run](https://app.buildbuddy.io/invocation/80add329-661c-41d6-ad66-a4864d30f246)
passed all seven targeted gate, streaming, Gateway, MCP and architecture tests.
The [strict typing comparison](https://app.buildbuddy.io/invocation/9d7d92b0-31d0-41cf-acf4-f6c633286e6f)
went from 4,358 to 4,348 diagnostics. Eleven MCP production diagnostics were
resolved. A Vision test introduced one unknown type in the FastStream
lifespan accessor, assigned to the orchestration typing follow-up.

| Follow-up | Contract and evidence |
| --- | --- |
| Vision shutdown and test fixtures | `telemetry/tracing.py` attempts every OTLP cleanup and logs failures by class. Test mocks in `tests/{test_main,test_telemetry}.py`, `tests/actors/test_actor_processor.py` and `tests/streaming/test_faststream_app.py` keep awaited handles typed. The FastStream lifecycle protocol removes the unknown accessor above and tests exercise identity through the decoder. [Telemetry fix](https://app.buildbuddy.io/invocation/292a64dc-71c0-42d0-acbc-fc7939c25bd7), [streaming and startup](https://app.buildbuddy.io/invocation/2b389968-8337-4246-9c47-46e99d8de7fa), [actor fixtures](https://app.buildbuddy.io/invocation/fce50da1-4234-40fa-b980-f3b91fd4fce7). |
| Vision Avro normalization | `streaming/codec.py` feeds normalized Avro bytes directly to Pydantic's JSON validator and preserves existing timestamp and nested-value representations. A local arm64 comparison at the pinned dependencies measured 17.12 to 10.33 µs median for 3.2 KB and 192.67 to 120.42 µs for 39.5 KB. [Contract test](https://app.buildbuddy.io/invocation/7c700035-ebad-497d-8e70-bfecfcb59192). |
| Gateway PolIS and MCP documentation | `adapters/outbound/polis.rs` reuses the already validated DNS answers when building its pinned HTTPS client and rejects special-use IPv6 ranges. `application/ports/sso.rs` and the touched use cases describe their fallible contracts. Seven PolIS cases passed. Three missing Rustdoc sections in the Gateway comparison fell to zero under the same lint flags. [PolIS regression](https://app.buildbuddy.io/invocation/3b49f22f-cc07-45ad-8dea-5b03b6fa4940), [strict lint comparison](https://app.buildbuddy.io/invocation/06f47418-9385-431c-99b8-7f7d796f8a24). |
| MCP service and core | Reviewed all nine unchanged `platform/mcp` paths against their previously verified revision and all service paths, including production modules, tests, manifests, build rules and skills. Typed the provider registry and HTTP response boundary, preserved valid legal search entries when another entry is malformed, and rejected Boolean dates. [Eight contract tests](https://app.buildbuddy.io/invocation/bb27e637-7e76-414a-9f35-869f155d3e1e). The [scoped final coverage](https://app.buildbuddy.io/invocation/c0ac1cd3-a83e-40cc-9b24-336764541896) measures 80 production functions and 43 test functions, with 15 intermediate production scores, none above 30, and none unmeasured. The strict provider checkpoint reduced MCP typing diagnostics from 31 to zero. Live OAuth and hosted ChatGPT are outside this evidence. |
| TeX bundle bootstrap | `infrastructure/dev/galadril_dev/tex_bundle.py` checks cache field types, the permitted file count and both digests. Its bounded stream is exposed directly to the tar reader without taking ownership of the source. `infrastructure/dev/test_bundle.py` proves that Boolean, string, zero and negative file counts are rejected. [Red regression](https://app.buildbuddy.io/invocation/c9b7a1a4-bd4e-4aec-8bc9-5f552b6c873c), [final bundle test](https://app.buildbuddy.io/invocation/5df991df-6261-4a16-a0a1-9281c4d16617). |

Vision scheduling remains open. The timer generates a command without a
record while the production GOL admission gate requires one. The scheduler
needs a trusted provenance contract and a test at that boundary.

The [next integrated consumer run](https://app.buildbuddy.io/invocation/96542ee7-04cd-49a2-9838-b4a65cab9336)
passed 13 targeted tests and the workspace architecture command. It included
the MCP provider, Vision fixture and TeX bootstrap follow-ups above.
The matching [workspace typing report](https://app.buildbuddy.io/invocation/c135adaa-8b25-46f6-b4ec-97d67708956e)
recorded 4,223 diagnostics, down 135 from 4,358 with no introduced diagnostic
signatures. Production went from 1,617 to 1,570 and tests from 2,448 to
2,360. Tools and examples remained at 293.

Vision replay now validates routing before publishing a result or lineage.
The execution path reuses its pre-commit routing decision. The [replay regression](https://app.buildbuddy.io/invocation/5a18688f-d852-4bf8-9afc-fb5cbef74464)
and [corrected handler suite](https://app.buildbuddy.io/invocation/0b4e0f36-6cac-4bc8-ab2d-93d179c7db18)
verify that an invalid cached branch emits nothing. The [orchestration coverage](https://app.buildbuddy.io/invocation/43ddd673-6ee7-4853-b107-92c7efa74f3b)
passed four test targets. It measures the outbox shutdown at CRAP 4, OTLP
shutdown at 6.29 and the validated publication path at 2. The scoped report
still has gaps in the actors, timer and Kafka normalization.

After the final Vision fixture and replay changes, the
[consolidated BuildBuddy run](https://app.buildbuddy.io/invocation/892b6445-0895-4557-8709-449c6e431a31)
passed 15 targeted tests and the workspace architecture command. Strict
typing reached 4,220 diagnostics, 138 fewer than the reference and zero
introduced signatures. Production remains at 1,570, tests fell to 2,357,
and tools and examples remain at 293. [Strict Python evidence](https://app.buildbuddy.io/invocation/3dcd8380-1546-4161-a8e6-ce779cdefdb3).

### Pipeline workspace canvas

`front/dashboard/app/components/Pipeline/Workspace.vue` delegates the
interactive graph, viewport and selection to the 155-line `EditorCanvas.vue`
and retains workflow state, Registry operations and undo history. Its
typed `EditorCanvas.d.ts` handle describes selection and fitting in TSDoc.
`front/dashboard/tests/pipeline-ui.spec.ts` characterizes keyboard zoom,
fitting, legend disclosure, selection and undo. The same browser contract
passed before and after the extraction, alongside the dashboard's
formatting, typed ESLint, Vue TSC and policy checks.

- [Characterization before extraction](https://app.buildbuddy.io/invocation/5821d821-e5e0-479d-aac5-04b4b29b224c)
- [Three Pipeline targets after extraction](https://app.buildbuddy.io/invocation/501c2f14-2874-443a-a143-e7524f8633ee)
- [Four frontend quality targets](https://app.buildbuddy.io/invocation/038145e3-65a2-4c72-89a5-024abb9201c7)

`RoutingForm.vue` now delegates metadata condition rows to
`RoutingMetadataConditions.vue`. The component owns row identity and emits
the typed path-to-value mapping expected by Registry. The browser test
covers adding, removing, applying and reopening conditions.
[Before extraction](https://app.buildbuddy.io/invocation/a1b691a5-5d23-4f15-9a4a-979d5f03b87f),
[Pipeline tests](https://app.buildbuddy.io/invocation/2b352312-9472-4cfa-93f3-b2d00f720ffd),
[frontend quality](https://app.buildbuddy.io/invocation/73acfae4-1513-4ff5-94aa-2d8248479c2a).

### Vision compute and Gateway audit follow-ups

Vision `compute/{helpers,tasks}.py` and `adapters/{builtin,inference}.py`
validate canonical document evidence, reject invalid spatial numeric values
and let the resolver borrow read-only inputs. Tests in `tests/compute`
verify the changed contracts. The
[four scoped BuildBuddy targets](https://app.buildbuddy.io/invocation/9db0a33b-4577-4bfb-97b5-f77c6f248983)
pass with zero CRAP scores above 30 and zero missing measurements in the
compute and adapter scope. The workspace coverage gate remains open.

Gateway's `application/usecases/{audit,uploads,document_scheduling}.rs`
document seven error contracts and the ordering of concurrent scheduling
failures. [Clippy](https://app.buildbuddy.io/invocation/03e9e9ee-12bc-4783-93f2-d25e6e0b95db)
reports zero diagnostics at the reviewed sites. The
[upload and scheduling tests](https://app.buildbuddy.io/invocation/05e2746b-d33a-4d0e-9987-009902ab0a7c)
pass 21 cases, and [Gateway Rustdoc](https://app.buildbuddy.io/invocation/534574f7-5ba9-4c4e-a45c-195e38060f0d)
passes.

### Compiler contracts, upload validation, and Vision state receipts

The document compiler's application, queue, storage, authority, supervisor
adapter, and worker contracts now describe their error boundaries.
Clippy and Rustdoc pass for the document compiler and worker targets.
BuildBuddy passed the queue, transport, supervisor and sandbox policy tests.
[BuildBuddy](https://app.buildbuddy.io/invocation/9474a047-93c2-41b0-973f-12d7e4409337).

Gateway documents the remaining four upload-related contracts in
`application/ports/audit_store.rs`, `application/usecases/identity.rs`, and
`domain/storage/key.rs`. The upload key validator enforces the existing
255-byte component limit explicitly and uses the existing allowlist for
the platform-independent checks. Windows retains its OS-specific check.
On arm64 macOS with Rust 1.99.0, seven paired release samples on four valid
names measured a median of 2.023 µs to 0.214 µs for the full validator.
The 19 upload tests, including the 255/256-byte boundary, and Clippy passed
under Linux. [Rustdoc contracts](https://app.buildbuddy.io/invocation/0b651d28-fcb3-40b3-87e8-e4e1cd68344b),
[validator tests](https://app.buildbuddy.io/invocation/f220449c-5791-4251-8c6c-b3ff4dc98f5e).

Vision `connectors/postgres/graph.py` preserves derived state proposals and
their GOL receipts when appending state batches, and rejects mixed tenants
before authorization. Its graph and compute consumers passed on BuildBuddy.
The scoped report measures the on-connection insertion at CRAP 22.93
with 64.29% branch coverage. The workspace reference used a different
target set, so its score remains separate. Four graph-test typing
diagnostics were resolved in the local check. Live PostgreSQL/GOL and the
workspace coverage gate remain open.
[Vision coverage](https://app.buildbuddy.io/invocation/248a4560-c6cd-4b94-824a-66dbd379ec56).

### Compiler callback and Scribe document tools

Gateway's `adapters/inbound/document_compiler.rs` requires a single binding
header on bind requests. The existing bearer and delegation checks retain
their order. The new regression exercises missing, single and duplicate
headers, including duplicates with identical values. Clippy and Rustfmt
passed. The callback end-to-end scenario was outside these targeted runs.
[Failing regression](https://app.buildbuddy.io/invocation/deddd579-6f09-4d1d-9d37-af7281d1f018),
[passing regression](https://app.buildbuddy.io/invocation/07b345cc-9645-4e03-bf6c-4d2903fb513f),
[strict lint](https://app.buildbuddy.io/invocation/be0cfd47-6b06-4abc-9047-d9971235d17b).

Scribe's `document_tools.py` validates compiler submission identifiers and
job statuses at the wire boundary. Invalid responses enter the existing
recoverable tool path and cannot trigger publication. `test_document_tools.py`
exercises the SDK context, malformed statuses, lifecycle actions and versioned
reads. `tests/BUILD.bazel` declares those SDK dependencies. Strict BasedPyright
reports three fewer production and 22 fewer test diagnostics, leaving zero in
the two Python files. Registration CRAP drops from 233.68 to 1. All eight
production functions have measurements. `compile_document` (15.76) and
`document_templates` (12.52) retain cohesive workflows. The sixteen test
functions score below 10. Ruff, Gazelle, architecture and three consumer
targets passed with the strict lockfile.
[Typing](https://app.buildbuddy.io/invocation/6de2d60c-52f9-4c1f-a916-d7e945121f87),
[coverage](https://app.buildbuddy.io/invocation/85906ee0-7ebf-4ac9-87af-84b199737106),
[consumer tests](https://app.buildbuddy.io/invocation/361bd325-2ddc-4ba8-bc91-1a6799c332a7),
[Gazelle](https://app.buildbuddy.io/invocation/7f558ac2-66f1-4a7b-a432-7e3777801f61),
[architecture](https://app.buildbuddy.io/invocation/96bbf50b-c3fe-486d-a0bd-857327b9d9e7).

### Vision graph traversal and consolidated typing

Vision `connectors/postgres/graph.py` now applies the neighbor limit across
all eligible hops. The query orders candidates by canonical ID within each
hop. Expansion below the minimum hop can still use the full budget. The
same Apache AGE fixture in `test_eskg_contract_e2e.py` reproduced five
neighbors for a cap of three before the change, then verified the cap, tie
order, minimum depth and tenant isolation. `test_graph.py` checks the bound
and tenant predicates. The graph, compute and causal consumers passed.
Using the same scoped coverage targets, CRAP fell from 18.27 to 16.99 with
79.31% branch coverage. The deterministic breadth-first traversal retains
one SQL round trip per explored hop. Fifty pre-existing test diagnostics
remain in the two Vision test files.
[Failing AGE regression](https://app.buildbuddy.io/invocation/86d1e495-8807-46b1-bcb1-d41e552efd4d),
[passing AGE regression](https://app.buildbuddy.io/invocation/6488e79e-38af-4db4-a119-6c2ab639cda2),
[coverage](https://app.buildbuddy.io/invocation/cc945aeb-0f27-4826-b3a9-9bc2d3d305de),
[causal consumer](https://app.buildbuddy.io/invocation/9c2c95f9-d8fa-4735-b90e-6bb3188bb384).

The strict BasedPyright checkpoint at `c0b458d2e`, before the graph traversal
lot, reports 4,176 errors across 545 files. Compared with the previous
consolidated report at 4,220, there are 44 fewer diagnostic instances and
no new file, rule and message combinations, comparing multiplicities and
ignoring line shifts. The initial reference was 4,358 errors. The strict
workspace gate remains open.
[BasedPyright report](https://app.buildbuddy.io/invocation/68811fd4-5f44-4494-a6f0-457243545ddd).

### Ontology remote authorization and Scribe transport

The Docker remote archive regression reproduced a Cedar evaluation recursion
limit on the merged baseline in the debug profile. Increasing the test stack
confirmed the cause. The production change in `authorization/decision.rs`
gives the synchronous evaluation a bounded alternate stack when necessary,
while retaining Cedar diagnostics and fail-closed authorization. `stacker`
keeps the existing locked version and is declared directly for the
authorization feature. The default-stack debug regression, all four release
security and archive targets, and strict Clippy and Rustfmt passed.
[Failing baseline](https://app.buildbuddy.io/invocation/1649aa34-b424-4881-801a-27070818c71c),
[debug](https://app.buildbuddy.io/invocation/6d27830e-ee97-4af1-bb6b-0a59b064405d),
[release](https://app.buildbuddy.io/invocation/43a67bdb-11d1-4c35-b9a4-50b6e243e215),
[lint](https://app.buildbuddy.io/invocation/b1fba0d6-df08-4f45-a78a-5606be3a3981).

Scribe `sandbox.py` enforces its response byte limit on the raw stream and
rejects encoded worker responses before reading the body. The transport
tests cover the exact byte limit, response validation, cancellation and
stream closure. Both the transport and isolation tests passed, as did
Gazelle. The combined module coverage puts `_remote` at CRAP 18.81 and
77.78% branch coverage, against 210.00 and no exercised branches in the
workspace reference. All seven measured functions are at most 30. The
six transport tests score between 1 and 2. A pre-existing Monty typing
diagnostic in the local backend remains.
[Failing transport regression](https://app.buildbuddy.io/invocation/5c30d40b-9107-492c-9fee-cca766ade216),
[passing tests](https://app.buildbuddy.io/invocation/fae87081-a75b-470b-bb11-bf33fda1f3ef),
[combined coverage](https://app.buildbuddy.io/invocation/862eb011-e9cc-4d92-9fab-7e55b548d6ea),
[Gazelle](https://app.buildbuddy.io/invocation/fde5a662-b0a6-4c5e-b89c-d17ec389e9c7).

### Dashboard search ownership

`front/dashboard/app/utils/paged-search.ts` captures the query and its
continuation before publishing loading state. A synchronous replacement
cancels the old request before it can call the transport with the stale
cursor. `front/dashboard/tests/admin.test.ts` exercises that transition,
invalid pages and the cap on retained results. All 33 administration tests,
the four dashboard engineering checks and the active palette's targeted
browser scenario passed with the strict lockfile.
[Failing regression](https://app.buildbuddy.io/invocation/1edaf3d3-45ec-463d-befc-5d3d62ed09f1),
[tests](https://app.buildbuddy.io/invocation/da30d583-e23f-4c92-8f14-51a9d77c7d81),
[engineering checks](https://app.buildbuddy.io/invocation/906eefbe-8db5-4d78-b372-61931deda624),
[browser](https://app.buildbuddy.io/invocation/e3a17534-c5ec-41eb-a1e0-fd7de3485dc5).

On the same coverage target, CRAP for `createPagedSearch` fell from 19.44
to 16.13, with branch coverage rising from 89.29% to 92%. The baseline
wrapper's optional summary failed after the coverage receipt and report
had been produced. Those baseline artifacts were verified independently.
[Baseline coverage](https://app.buildbuddy.io/invocation/6d5e7ed2-11e4-4ab1-8033-435b0463e458),
[final coverage](https://app.buildbuddy.io/invocation/0e7d4478-ee1c-4951-b053-94a404df0313).

### Grounded SAM tensor contracts

`models/image/grounded_sam.py` now holds the processor, tokenizer and ONNX
sessions as one loaded state. It validates processor tensor outputs before
feeding ONNX and preserves the detection response shape. The regression
drives the public model API with fixture sessions and verifies rejection of
an invalid processor output, exact box and label results, and reuse of the
contiguous pixel buffer. The test and its Bazel dependency are in
`machine-learning/galadril-inference/tests/models`.

BasedPyright 1.40.2 reports 135 fewer diagnostics in the production file,
leaving zero. The eight pre-existing diagnostics in `test_onnx_models.py`
are unchanged. Ruff passed locally. The 18 ONNX and download test cases
passed under the strict lockfile. Inference with downloaded weights and
on a GPU remains unverified.
[Failing regression](https://app.buildbuddy.io/invocation/d980b4bc-de11-4fc7-accc-dcdea5fef023),
[consumer tests](https://app.buildbuddy.io/invocation/d2ad261a-7a3f-46b8-aafe-f80b90f6f3a1),
[typing](https://app.buildbuddy.io/invocation/f737d20b-0300-4daf-b4cf-e52adf28a55e).

### Vision PostgreSQL test typing

`tests/postgres/test_client.py` exercises pool lifecycle through the public
connection contract and verifies awaited operations on typed doubles.
`tests/postgres/test_graph.py` verifies query construction at the same
boundary as execution, including bound Cypher parameters, tenant checks
and invariant failures. `tests/postgres/BUILD.bazel` declares the revised
fixtures' dependencies. LibCST handled repeated fixture signatures and
mock cursor bindings. The lot modifies test code only.

The strict report on the isolated lot goes from 48 to zero diagnostics
in the client tests and from 46 to zero in the graph tests. The two
remaining Vision production diagnostics are present on both revisions.
Ruff and Gazelle passed. The PostgreSQL client, graph and vector suites
passed all 78 cases with the strict lockfile.
[Typing](https://app.buildbuddy.io/invocation/e8d91109-964d-41ad-949f-89d6c6b10866),
[tests](https://app.buildbuddy.io/invocation/042084a7-f3f3-48ab-9b60-5368d303a8fe),
[Gazelle](https://app.buildbuddy.io/invocation/67d57cb5-07e6-4373-88cc-a7f17a535277).

### Amarth graph node types

Amarth `router.py`, `estimation/dowhy.py` and
`estimation/heterogeneous.py` now describe graph keys as hashable column
labels. Graph operations that preserve their input key type remain
generic. The test and example graph producers carry the corresponding
annotations, including the two fixture consumers in `tests/e2e`.

The isolated comparison removes 11 generic type omissions and 86
cascading diagnostics with zero newly introduced diagnostic signatures.
It resolves 64 production, 24 test and three example diagnostics in
Amarth, two in Vision's causal runner and four in the E2E fixtures. Ruff
passed locally. Nine test targets and Gazelle passed with the strict lockfile.
`simulation.py` retains its existing `DiGraph` finding. The pinned DoWhy
graph protocol and NetworkX name the `predecessors` keyword differently.
The simulation correction remains a separate candidate pending a sound
typing contract.
[Typing](https://app.buildbuddy.io/invocation/a0aded31-2f4d-4345-9c04-0d2a58a137df),
[consumer tests](https://app.buildbuddy.io/invocation/4cb0725c-d259-42ec-a574-9b0b76f4c5fb),
[Gazelle](https://app.buildbuddy.io/invocation/75411e8c-e3aa-40ed-bb24-2b15f7a79572).

### Consolidated typing and coverage executor

At `4a8f6e6b4`, strict BasedPyright reports 3,850 errors across 546 files,
including 1,366 in production, 2,194 in tests and 290 in tools and examples.
That is 326 fewer instances than the previous consolidated checkpoint and
508 fewer than the initial reference. The file, rule and message comparison
finds zero new diagnostic signatures. Architecture passes at the same
checkpoint. The strict typing gate remains open.
[Typing](https://app.buildbuddy.io/invocation/eff69edd-7428-4754-8bfd-791a2610d212),
[architecture](https://app.buildbuddy.io/invocation/afaae51c-ab95-4ae1-8e94-770392fee84c).

The first consolidated coverage replay failed in the document compiler's
worker test because its executor lacked the required Landlock rights. The
standalone kernel probe reproduced the incompatibility. Both tests now use
Firecracker with external networking disabled. `test_worker.py` stages
fixtures on Bazel's test volume. The worker test requests two CPUs and 3 GB
for its concurrent compilations. The probe and all nine worker cases pass
under coverage, with the original Landlock, seccomp and worker limits.
The full replay at `0231ef3c7` passes all 297 coverage targets and emits
an attested report. Compared with the initial reference, blocking CRAP
scores fall from 511 to 501 and intermediate scores rise from 1,151 to
1,158. The 379 missing measurements remain. The CRAP gate still fails.
[Failing coverage replay](https://app.buildbuddy.io/invocation/16cf0966-b365-46ac-81be-56d55275a25d),
[executor probe](https://app.buildbuddy.io/invocation/ce881b71-9a45-4613-bc32-c6d6da5e8e0b),
[passing scoped coverage](https://app.buildbuddy.io/invocation/5184aa1a-2ec1-4ebf-883e-b02ec0a2f463),
[consolidated replay](https://app.buildbuddy.io/invocation/c74e52db-1767-4dea-8c05-95a6587bc0e5).

### Gateway indexing, Registry dependencies, and plugin mail transport

Gateway's `application/usecases/documents.rs` now preserves the bounded
warnings that PostgreSQL uses to retry or suspend a document indexing job.
Seven new scenarios exercise publication, resumed enrichment, input
validation and private evidence in `documents/index_tests.rs`. The red
case observed the loss of `extraction_unavailable`. The correction and
the existing PostgreSQL transition test pass. Comparable coverage moves
`index_job` from CRAP 2162 to 48.28, and `source_content` from 42 to 6.
The former remains blocking. The 38 test entries are measured separately
and have a maximum score of 15.
[Failing regression](https://app.buildbuddy.io/invocation/a713b28b-a560-4421-a174-0deb9a943289),
[tests](https://app.buildbuddy.io/invocation/1cf91fbe-5b71-4fd7-9738-1b34ca82b37e),
[PostgreSQL](https://app.buildbuddy.io/invocation/f9760565-0adf-47c5-b166-7529bc24ec99),
[coverage](https://app.buildbuddy.io/invocation/028193eb-45c7-4265-ae0a-2d40cca90e32),
[Rust checks](https://app.buildbuddy.io/invocation/d920681e-ba72-4011-a653-dd9698ac5b2f).

The next Gateway lot validates the privacy stamp and digest length before
reading source evidence. It separates evidence preparation from index job
transitions. Exact regressions reproduced the acceptance of an invalid
privacy stamp and a read before checksum validation. Twelve Gateway cases,
the PostgreSQL consumer, Rustfmt, Clippy and Rustdoc pass. On the same targets,
`index_job` falls from 48.28 to 29 with 100% measured coverage, while `tick`
falls from 90 to 9.02. The 44 measured test entries have a maximum of 16.
The remaining orchestration in `index_job` keeps the ordered stage and publish
operations together. `search` and `graph_view` retain blocking scores.
[Failing regressions](https://app.buildbuddy.io/invocation/10e76ecd-39ec-4ec2-8d4d-696b5e094f32),
[tests](https://app.buildbuddy.io/invocation/842dec3c-6086-445b-b062-f9582eb77d14),
[Rust checks](https://app.buildbuddy.io/invocation/b0282992-ba70-4904-b6af-f3545bd87195),
[before coverage](https://app.buildbuddy.io/invocation/c4734e53-a2c3-499a-bdd9-fe8b00c8b2ef),
[after coverage](https://app.buildbuddy.io/invocation/0dcd6ffe-16c3-4f6e-b34a-10c97448255a).

Registry's `gol_service.rs` applies the 31-owner dependency budget
consistently during preview and approval. The Registry tests cover an
over-budget preview, owner deduplication, tenant and revision pinning, and
the authorization floor. The 32 tests and strict Rust checks pass. On the
same coverage targets, `prepare` falls from 330.31 to 25.79 and
`compilation_sources` from 341.03 to 267.72. The latter remains blocking.
A published dependency fixture is the next coverage priority.
[Failing regression](https://app.buildbuddy.io/invocation/fd1091eb-319c-480a-86a3-0410dfcf46da),
[tests](https://app.buildbuddy.io/invocation/8e3d018f-0264-426d-a3c2-9ade058bfa3f),
[Rust checks](https://app.buildbuddy.io/invocation/9c0268fe-c047-4301-ab09-d8ab985832d9),
[coverage](https://app.buildbuddy.io/invocation/46bb1219-4b78-49d2-8688-80b485b7e4d4).

Registry's `tests/gol_remote.rs` verifies progressive dependency admission,
the published source revision alongside a newer draft, rejection of a stale
transitive plan, and archive immutability during validation. Its Docker
target reuses the Ontology RustFS fixture. The test reuses the already locked
`testcontainers` version. Only the Rust crate-universe module extension
changed in the Bazel module lockfile. The real RustFS test passed with no
skips, and Rustfmt and Clippy passed. The expanded CRAP comparison uses the
original three Registry targets plus the live test. With the new evidence,
`compilation_sources` measures 41.98 at 76.30% coverage and remains blocking.
On the three original targets it measured 267.72 at 35.84% coverage. The
new test is selected in the global coverage lane to preserve this evidence.
The selection check found exactly one addition, from 297 to 298 targets.
[RustFS test](https://app.buildbuddy.io/invocation/e9491d45-c087-433b-a076-0ec2e8ef2eb7),
[Rust checks](https://app.buildbuddy.io/invocation/c90bc8c8-7ecc-423f-b498-90a6e385099a),
[expanded coverage](https://app.buildbuddy.io/invocation/0e27cabc-2b8e-4256-bac1-190f56537a82),
[selection check](https://app.buildbuddy.io/invocation/da15ef07-0b9c-4767-891c-51ccc3dce240),
[global collection](https://app.buildbuddy.io/invocation/49038ce6-c44c-43b9-bc71-52fa8e881b09).

Plugin `utils/transport.py` validates IMAP payloads before parsing UID
state, search results or message literals. Malformed input yields a
bounded domain error. Tests in `test_utils_transport.py` confirm that the
failure leaves the message consumer and durable cursor untouched. Strict
typing removes 12 production and 72 test diagnostics. Five Bazel targets
and scoped Gazelle passed. Recursive Gazelle exposed a pre-existing
formatting delta in `plugins/utils/tracker/BUILD.bazel`. Applying that
formatting cleared the recursive check. The tracker Rust test and Rustdoc
target still pass.
[Failing regression](https://app.buildbuddy.io/invocation/07c7d265-60a1-4026-b301-14f321f623fd),
[tests](https://app.buildbuddy.io/invocation/3657a7e6-8cac-4010-95fc-ee8fb7edcb0a),
[typing](https://app.buildbuddy.io/invocation/82a1fec0-199b-4370-b638-3b7863eb9d06),
[Gazelle](https://app.buildbuddy.io/invocation/50175f38-ddd9-44ca-8e2f-52f120082458),
[recursive Gazelle and tracker checks](https://app.buildbuddy.io/invocation/b55c1e91-8a6e-4d87-8b81-5e86c454782d).

### Scribe evidence prefetch

`galadril_scribe/runtime.py` stops streaming a Gateway evidence response at
the 256 KiB budget and continues the generation when an optional native
web lookup fails. Runtime regressions reproduce both previous failures.
The runtime and teams tests and Gazelle passed with the strict lockfile.
The strict report on the Scribe candidate records 3,762 diagnostics, four
fewer than the prior plugin checkpoint, with zero new signatures. The two
prefetch functions score 8.03 and 7.10. On the same runtime test target,
`_generate` moves from 2197.15 to 2161.45, with its complexity falling from
149 to 134. Its blocking score remains open.
[Failing regressions](https://app.buildbuddy.io/invocation/335e35c2-ec35-4aa0-bd32-ac6c4faf0455),
[tests](https://app.buildbuddy.io/invocation/e591e0da-bbf9-4679-9c97-fc851f589133),
[Gazelle](https://app.buildbuddy.io/invocation/41dcb180-3199-4de0-8ea1-620956fcdde3),
[typing](https://app.buildbuddy.io/invocation/1275e0e4-da2d-44f5-8d01-ef651fc3ecf6),
[before coverage](https://app.buildbuddy.io/invocation/0029e214-f5f5-4089-8b83-b7e53298818b),
[after coverage](https://app.buildbuddy.io/invocation/6f8d4f44-e452-4f5e-9a23-ffa9512b7a26).

### Presubmit execution on BuildBuddy

The initial presubmit run reached the BuildBuddy one-hour execution limit
while `pipeline_lifecycle_test` was running. The rerun at `8375c7e7d`
uses the same release profile, presubmit tag filter and strict lockfile.
The three disjoint invocations cover the workspace outside `tests/e2e`,
the other E2E tests, and `pipeline_lifecycle_test`. All three results are
required for evidence on this snapshot.
[Timed-out run](https://app.buildbuddy.io/invocation/8af37467-6ae9-46f2-90b5-ff205e0df1d3),
[workspace](https://app.buildbuddy.io/invocation/cccd4903-23ae-4e31-a1b4-34fd1d8393d1),
[E2E](https://app.buildbuddy.io/invocation/ff532a5c-03e5-469c-b177-d2bdad55976b),
[pipeline lifecycle](https://app.buildbuddy.io/invocation/d66013d6-6460-4882-bdfd-80fce4d6a792).

The release image check at `0231ef3c7` built the 14 OCI image targets
selected by the publication graph, using the release and multiarchitecture
publishing platforms with the strict lockfile. The invocation only built
the image artifacts. [BuildBuddy image build](https://app.buildbuddy.io/invocation/a91acd95-46a8-4ff4-acb9-5834ce9fc6a7).
The separate database image test passed on `711e78b19`.
[Database image validation](https://app.buildbuddy.io/invocation/44effe78-e13c-4fa8-89d3-6418ab9a440a).

### Parallel continuation from `3e356a9b4`

The original integration checkout was clean at `3e356a9b4`. Its Git metadata
is read-only in the execution sandbox. A local shared Git clone preserves that
commit as the integration base, with detached worktrees for implementation.
The main checkout and its existing lockfile edit remain separate. Only signed-off
local commits are collected on the integration branch.

On the older presubmit snapshot `8375c7e7d`, the core partition passed all
296 tests and pipeline lifecycle passed in 514.7 seconds. The remaining E2E
partition reached its 55-minute limit. These runs precede the current changes.
[Core](https://app.buildbuddy.io/invocation/cccd4903-23ae-4e31-a1b4-34fd1d8393d1)
· [Pipeline lifecycle](https://app.buildbuddy.io/invocation/d66013d6-6460-4882-bdfd-80fce4d6a792)
· [E2E timeout](https://app.buildbuddy.io/invocation/ff532a5c-03e5-469c-b177-d2bdad55976b).

The consolidated coverage run at `3e356a9b4` passed all 298 selected tests
on Bazel 9.3.0. The source fingerprint and LCOV digest match the retained
receipt. The report measures 7,860 functions, including 484 above 30 and
1,153 in the review band. The 379 missing measurements keep the gate red.
The largest missing groups include E2E, inference and ontology. The
coverage query omits several Docker tests that own missing paths, including
the database extensions, Envoy proxy and Vision SpiceDB contract tests.
All three tests pass when instrumented in a separate collection at the same
source fingerprint. That collection measures 49 previously missing functions
in the three test files. The query now selects the three tests explicitly.
The next combined LCOV run must verify the effect on the workspace report.
[Coverage and report](https://app.buildbuddy.io/invocation/49038ce6-c44c-43b9-bc71-52fa8e881b09)
· [Bazel test run](https://app.buildbuddy.io/invocation/691ded06-6e63-4be8-a67c-aaeb959c6030)
· [Docker coverage](https://app.buildbuddy.io/invocation/711bb611-ffcd-40d5-8e18-89c964e3d269).

| Scope | Current local checkpoint | Verification and open work |
| --- | --- | --- |
| Gateway search and graph | `03a6096a1` | Ranking and expansion behavior under scoped evidence. [Targeted checks](https://app.buildbuddy.io/invocation/4bd236a0-390d-4991-ae40-a400ff43c806). |
| Registry and GOL | Agent commit `ddfd50cd3` | Published dependency generation and companion ownership. [Red](https://app.buildbuddy.io/invocation/1f0b3e9f-465d-4b74-98c7-a8762282669e) · [Rust checks](https://app.buildbuddy.io/invocation/b7a91d0c-1fba-4350-b81b-8b21f953af6a). |
| Vision Compute | `337003d43`, `34a150dba` | Four uncached targets pass for bounded identity links. Replaced the private test entry point in a separate commit. [Coverage](https://app.buildbuddy.io/invocation/abcd1587-9a7f-409e-9b9c-f2e2352c453b) · [Public sink follow-up](https://app.buildbuddy.io/invocation/daca1a01-6adf-41f4-88f5-1743173bd7b6). |
| Vision Vector Storage | `418156556` | One live authorization permit per write batch. 39 vector and 59 Compute cases plus Gazelle pass. All 21 functions measured, and the two earlier blocking scores fall to 19.01 and 10.05. [Tests](https://app.buildbuddy.io/invocation/693a97e1-79f5-4c0a-a007-53684ee7e28b) · [Coverage](https://app.buildbuddy.io/invocation/6b4b795a-1352-4151-86ff-91333e394cd4). PostgreSQL graph is the next independent lot. |
| Vision memory, inference and routing | `1b6d6c6bf`, `0dd519345`, `f19ccc99c` | Validate memory passage correlation, drain cancelled native inferences and validate Scribe routing responses. Streaming shutdown, application execution and test doubles remain separate lots. [Memory](https://app.buildbuddy.io/invocation/66e905a6-0b9f-4c26-b0cc-27620329fca1) · [Inference](https://app.buildbuddy.io/invocation/12587f10-b502-44d7-81e7-07bd6557a611) · [Routing](https://app.buildbuddy.io/invocation/1a559b5d-cf44-4727-ad01-cd16bbb6a090). |
| MCP and plugins | `1aa46ab74` | MCP legal overlap coverage and checks pass. The service report measures 98 functions and no blocking score. MCP document publication and Utils service typing remain independent. [MCP](https://app.buildbuddy.io/invocation/3b055712-3288-4b87-8ffe-6b11dfc50798). |
| Scribe and compiler | `a7d0345f1`, `953bd0a8d` | No compiler Python diagnostic in the scoped BuildBuddy comparison, with 12 resolved and no new signature. Scribe resume is active. [Typing](https://app.buildbuddy.io/invocation/769166c7-87c5-4c11-b516-09b972391433) · [Scribe red](https://app.buildbuddy.io/invocation/8ecea624-de90-406c-bc47-17395387486e). |
| Dashboard | `23ce9ff0c`, `1ad47d708` | Bind Access Map cursors to their query. The delayed response case reproduced in Chromium and passes locally. Strict remote verification remains in progress. |
| Eru, inference models and Amarth | `628188c62`, `c5af0fa6a` | Eru merger clears 28 diagnostics, three scoped scores remain below 10, and Bazel and Gazelle pass. Amarth targeted checks, Eru LLM contracts and Prithvi remain active. [Eru](https://app.buildbuddy.io/invocation/cb88bf92-b7c3-4467-9929-86acd4e6ccd2) · [Amarth](https://app.buildbuddy.io/invocation/168dcb42-d967-4f83-84cd-770fef82fe05). |
| Pipeline and development infrastructure | `1d623ca3a`, `3616226b8`, `92fe9802e` | Pipeline typing and direct parser/config test execution. Duplicate upstream edges also require compatibility with existing published unions. The bootstrap check passed five Bazel targets. [Pipeline](https://app.buildbuddy.io/invocation/1778701c-12ef-47ae-a713-30061d89411a) · [Bootstrap](https://app.buildbuddy.io/invocation/dc38b287-3167-454c-b74d-80ec03e96fda). |
| Telemetry | Prior review retained | The 30 paths are identical to the reviewed tree at `a51ba1e61`. Consolidated BasedPyright has no telemetry diagnostic. The coverage report measures all 22 applicable functions, with a maximum score of 8.125. |

Targeted evidence applies to each submitted source scope. Workspace strict
typing, CRAP, source review, E2E and artifact results on the consolidated
revision are still required.

### Industrial review and verification

Component owners review security boundaries, failure behavior, test oracles,
resource costs, design, readability and public contract documentation alongside
the mandatory gates. Include relevant callers that have no automated finding.
Establish behavioral failures or negative controls before remediation. Compare
the same representative input before and after a significant optimization.
Keep quantitative quality gates and all existing protection controls active.

Independent reviewers cover authentication and delegated authority, tenant
data and GOL, performance, test effectiveness, and architecture. They send
findings to the component owner. Any implementation by a reviewer receives
an exclusive write scope. The engineering references are
[OWASP ASVS 5.0.0](https://asvs.owasp.org/),
[NIST SSDF](https://csrc.nist.gov/pubs/sp/800/218/final),
[Google Engineering Practices](https://google.github.io/eng-practices/review/reviewer/),
and [Microsoft Pragmatic Rust Guidelines](https://microsoft.github.io/rust-guidelines/).

| Independent evidence | Outcome and ownership |
| --- | --- |
| Authentication and delegation | Gateway checks tenant, actor, project, thread and generation when loading a Scribe checkpoint, and revalidates the sources. The reviewer identified buffered authorization response bodies with late size checks. The Utils owner handles Gateway responses and the independent reviewer owns the host MCP transport patch. |
| Tenant data and policy | Vision's schema enforces RLS, while the application pool relies on the promised effective role. A separate PostgreSQL client owner is verifying the role at connection setup. The Kafka test checks tenant consistency after delivery. Broker producer authorization remains an external deployment assumption. |
| Test effectiveness | On Pipeline, the independent mutation run confirms three failures when deduplication is removed. Replacing stable order with sorted order survived the original 22 tests. The new permutation property rejects that mutant in five cases and passes all 28 cases on the reference. [BuildBuddy mutation check](https://app.buildbuddy.io/invocation/9c2ffe4d-9a72-4d64-a566-4b8be7c30832). |
| Performance | With eight 1,024-dimensional writes under the GOL request limit, a paired local benchmark uses the actual GOL runtime and HTTP and SQL doubles. Reusing the write permit halves canonicalizations from 16 to 8, preserves one begin, finish and SQL batch, and moves median execution from 13.76 to 11.41 ms in this local workload. |
| Architecture and lifecycle | The independent review confirmed the Registry admission/source split and the Scribe checkpoint boundary. It identified a non-serializable HTTP client constructed before the Vision actor transfer and an implicit Gateway ranking window. The corresponding owners are correcting resource ownership and proof bounds. |

BuildBuddy strict diagnostics at `cd00d59b7` report 3,265 errors across
548 files, compared with 3,762 at the preceding Scribe checkpoint. Signature
comparison finds 498 removed occurrences and one reformulated DoWhy argument
diagnostic in Amarth. All 86 Rust targets pass the engineering checks, and
Rustdoc, architecture and the database image test pass on this snapshot.
The complete Rust, frontend, E2E, image, typing and coverage evidence must
be refreshed against the final consolidated source.
[Typing](https://app.buildbuddy.io/invocation/5450238e-2cb1-4b13-a692-943730196d1e)
· [Rust](https://app.buildbuddy.io/invocation/706967c7-a7c8-4359-914f-7c2454aae8d5)
· [Rustdoc](https://app.buildbuddy.io/invocation/4f8b5b4f-2c0b-490b-8eef-0632e3e8e5c1)
· [Architecture](https://app.buildbuddy.io/invocation/9e151491-a23f-4a03-81f3-c21dff936713)
· [Database image](https://app.buildbuddy.io/invocation/7d5bccc4-2481-4d7c-8eea-cca705809217).

The coverage replay at `cd00d59b7` completed 299 of 300 tests successfully.
Pipeline Storage failed during Schema Registry setup before the transport
assertions. The fixture now replaces only the Avro decoder at its factory,
while keeping the real FastStream ingress and routing assertion. The final
five-target rerun and Gazelle pass. The original workspace LCOV is partial.
[Coverage replay](https://app.buildbuddy.io/invocation/5f377e18-c78b-4e33-884f-c2780a4744c6)
· [Vision follow-up](https://app.buildbuddy.io/invocation/219d8a6f-b4bf-4aa5-a8f2-0f4a4e2fb266).

At `06d00b3dd`, BasedPyright reports 2,863 errors across 549 files.
Compared with `cd00d59b7`, 411 occurrences are gone and nine signatures
were introduced in three files. The NumPy boundary, the Scribe stream
fixture and the Utils content-coding parsing each have a targeted correction.
The same checkpoint selects 304 coverage targets and includes its three
new Docker contracts. The consolidated replay is separate from the probe.
[Typing](https://app.buildbuddy.io/invocation/98b91cb2-a82f-4ec7-9203-855f76413b85)
· [Coverage target selection](https://app.buildbuddy.io/invocation/3326d25f-75b1-4bc2-9e07-88e0036991dc)
· [Coverage replay](https://app.buildbuddy.io/invocation/c070c2bf-2f92-4e1e-b521-fe6864b9e6fc).

The replay passed 303 of 304 tests. The dashboard browser case for
password, CSRF and submitter retention failed before the account menu
mounted. The remaining 37 cases in that browser target passed. The partial
LCOV measures all 49 previously missing functions in the three Docker
contracts. Frontend owns the browser failure investigation.
[Bazel coverage invocation](https://app.buildbuddy.io/invocation/50e8f6c9-f3ea-41d7-8d63-97d00e13146e).

| Follow-up | Scoped result |
| --- | --- |
| Gateway document retrieval | Ranking now accepts only documents submitted to the ranker and revalidates the live publication revision. Scoped coverage reports CRAP 16 for search and 7 for graph view. The isolated Rust benchmark preserves output and reduces median composition time from 2,224 to 1,237 microseconds at 128 passages per side. It excludes SQL and RPC costs. [Coverage](https://app.buildbuddy.io/invocation/7bab4d4a-77fd-4ac3-a079-2bd7df2f96b3). |
| Registry source loading | One pinned source read replaces two per dependency. The two-import fixture counts six total revision reads before and four after. Source digest, publication fence and retirement semantics remain tested. The lakeFS adapter still needs the consolidated E2E proof. [BuildBuddy](https://app.buildbuddy.io/invocation/78abd09d-ecd6-44db-ba68-5d58fb9dbf83). |
| Vision PostgreSQL and actor lifecycles | The application pool verifies its effective role before use. BuildBuddy runs Apache AGE with the application role and checks tenant isolation. MemorySink creates HTTP sessions inside the owning actor and closes them after idle time. Streaming drains publishers and closes Kafka on early exit. A separate reviewer reproduced a remaining race at publication rotation, which has its own corrective lot. [PostgreSQL](https://app.buildbuddy.io/invocation/0eda1d00-d6f4-4a81-a9f5-4e5319e8e88b) · [Memory](https://app.buildbuddy.io/invocation/37c14c7c-39e7-4e82-ab8e-4135f47729f5) · [Streaming](https://app.buildbuddy.io/invocation/ca1b674d-58e9-4f3e-946b-1db1b3c5d406). |
| Scribe, MCP and Utils | Closed consultations reuse checkpoint inputs without fetching discarded attachments or graph context. MCP and Utils bound Gateway response reads before decoding. The Utils writer lock covers setup and teardown. Scoped evidence leaves nine scores above 30 in Utils and substantial generation complexity in Scribe. [Scribe](https://app.buildbuddy.io/invocation/4588ac08-6195-4094-afe6-d01368c7b615) · [MCP](https://app.buildbuddy.io/invocation/835bbb3e-81b4-4d04-a3e6-3b65a623bc5f) · [Utils](https://app.buildbuddy.io/invocation/2ced021d-69ba-4b52-8516-e1eb0fe2fc31). |
| Inference | Prithvi and GLM OCR have no blocking or missing functions on their targeted collections. Prithvi corrects window geometry and bounds mask allocation in the synthetic CPU benchmark. GLM validates page counts and extraction schemas with no remote code. Whisper preserves native resource ownership across a prediction and tests diarization and fallback contracts. Official weights and accelerator performance remain outside these measurements. [Prithvi](https://app.buildbuddy.io/invocation/d5e9eb23-3fe1-45f9-bb95-e9b81e8077b7) · [GLM OCR](https://app.buildbuddy.io/invocation/cfb02849-df12-45e8-967b-4f2e4498cf32) · [Whisper](https://app.buildbuddy.io/invocation/7819e348-3444-48a2-8d0a-fe3c45739a45). |
| Pipeline and dashboard | Pipeline reports 97 measured functions, no missing measurement and no score above 30 in the scoped suite. Dashboard cursor ownership, keyboard operation and request isolation are covered. Nine frontend targets pass on `1242f7689`. [Pipeline](https://app.buildbuddy.io/invocation/8ce394dd-6eff-42cf-858c-77b14d3739b2) · [Frontend](https://app.buildbuddy.io/invocation/0911e06b-a24e-4f34-b783-c38f4d185c85). |
| Compiler and delivery | Cancellation signals the worker group immediately, reaps it in the blocking pool and retains the capacity permit through cleanup. The Linux worker microVM and engineering checks pass. The same worker binary disables LLVM instrumentation because the profile writer conflicts with Landlock/seccomp. Coverage of the separable worker logic has its own lot and the missing measurements remain blocking. [Compiler](https://app.buildbuddy.io/invocation/0d9ab1cc-9a01-4f58-82c9-4a36483cdbb7). |

The monorepo replay on `1242f7689` includes the core partition, four
disjoint E2E partitions, the pipeline lifecycle, the database image, and
the release image graph. Final acceptance also requires those consolidated
results alongside the targeted evidence.
[Core](https://app.buildbuddy.io/invocation/5714e8dd-e58b-4061-bd5c-e09580e84b29)
· [E2E 1](https://app.buildbuddy.io/invocation/b8f4ea5d-fd59-4b12-abe3-89de6669c113)
· [E2E 2](https://app.buildbuddy.io/invocation/49513b0a-1ca1-4b04-9e65-38adc9d8c73c)
· [E2E 3](https://app.buildbuddy.io/invocation/79ef7898-f060-4844-b739-866cdfe48af2)
· [E2E 4](https://app.buildbuddy.io/invocation/a5e5af47-d198-4ab5-80e9-d7fba8174609)
· [Lifecycle](https://app.buildbuddy.io/invocation/6223d1ec-8717-490d-9b90-40abc1818832)
· [OCI build](https://app.buildbuddy.io/invocation/d5c302ac-e3e8-44c1-9509-aaa4f99bca65).

### GitHub security alerts and compatible updates

The 15 requested CodeQL records are open on `main`, all at
`5a023f5b879148203c5ae2647e96e51d3f3610bf`. Each has one instance on that ref.
The static review maps the exact scanned code to the local integration branch.
The evidence below records typed decoding, scoped dispatch, fixed argument
vectors, and test-only paths. GitHub alert disposition requires a separate
scan on the relevant revision.

| Alert numbers | Static evidence and follow-up |
| --- | --- |
| #254, #223 | Gateway decodes a closed, tagged `ToolRequest` with unknown fields rejected, under a configured body limit. The delegated route checks grant, generation and operation scope. The OAuth route checks declared scope, the current user, tenant access and any selected project before dispatch. |
| #220, #219 | Gateway mail review checks the operation, positive revision and bounded identifiers. Draft save checks operation, distinct attachment IDs, document scope and authorization, and caps streamed attachment bytes. The delegated mail service validates the nested operation. |
| #218 | `AgentActivity` rejects oversized content and unknown fields. Its tagged DTO applies variant checks before activity can be stored or replayed. |
| #217, #216 | The kernel probe is a test fixture. It applies the worker policy before reading the bounded JSON frame. The production worker also sets its policy before reading and checks project and asset bounds before running Tectonic with shell escape disabled. |
| #209 | The IFC test starts its own executable directly. The argument list is fixed and its environment is cleared before the three fixture values are supplied. |
| #244 | BasedPyright runs through the pinned Python interpreter with absolute, workspace-contained source arguments and without shell interpretation. Module search now also omits the checkout working directory while retaining Bazel's import paths. [Gate test](https://app.buildbuddy.io/invocation/8ea7c6f5-d2fa-4657-8725-3f6b31b5d0d2). |
| #261, #260, #259, #258, #257, #256 | All six sinks are inside two Intake tests. The production caller reads its fixed `/schemas` root and checks canonical containment. Test directories now require an atomic, exclusive creation and use private permissions on Unix. A collision preserves the existing directory and its contents. [Checks](https://app.buildbuddy.io/invocation/be17e502-c8fd-4262-a505-ec562952cd7a). |

OpenTelemetry Python is updated to 1.45.2 and 0.66b2. The update affects its
14 aligned packages. Eight consumer targets and Gazelle pass. The SDK's
cardinality limit requires a separate production observation. The Node lock
resolves `cross-spawn` 7.1.2 for all four parents, with eight frontend targets
and a fixed-install MCP stdio check passing on Linux and macOS. `dnspython`
2.9.2 passes six consumer targets for DNS, mail and Scribe.
[OpenTelemetry](https://app.buildbuddy.io/invocation/8fcdedc9-5382-49e6-8b0f-7c87ee79dbb4)
· [Frontend](https://app.buildbuddy.io/invocation/a1a8e468-9334-4bdc-a305-fc09757fc85f)
· [Node MCP](https://app.buildbuddy.io/invocation/6f6944cc-0f3d-4bbf-9011-bca64f609fc2)
· [dnspython](https://app.buildbuddy.io/invocation/217a2495-2c70-4070-bced-0acb38be6c64).

`zip` 8.6.0 remains constrained by Tectonic and `tectonic_bundles`.
`rustls-webpki` 0.102.8 remains constrained by the libSQL dependency chain.
An upgrade of a direct dependency alone would leave the affected copy
resolved. These alerts remain open while a compatible source-level or parent
upgrade is assessed.

The strict workspace result is 2,707 errors at `1242f7689`, with 558
occurrences removed and no new signature compared with `cd00d59b7`.
At `a95cef621`, the total is 2,661. That result adds one PCA typing signature
in Amarth, with a typed-boundary correction included in the next checkpoint.
The refreshed Gazelle manifest passes. Whole-workspace Gazelle reports 50
affected BUILD paths on the baseline and 49 on `1242f7689`, with no new
affected path. Three existing paths have changed diff patterns.
[Strict report at 1242f7689](https://app.buildbuddy.io/invocation/7b98c8bb-0376-41c5-9f17-a985abebf87f)
· [Strict report at a95cef621](https://app.buildbuddy.io/invocation/7cebfb56-75e5-4a8c-ab4b-1fd2bac69a8f)
· [Gazelle baseline](https://app.buildbuddy.io/invocation/f7920d73-aac7-44b7-9b9f-fa2b637b8790)
· [Gazelle checkpoint](https://app.buildbuddy.io/invocation/bff3eb16-ac76-4f8e-9019-e30740960a1a).

### Latest consolidated checks and resource ownership

`a95cef621` builds all 14 OCI image targets and passes the pipeline lifecycle
test. Its core presubmit passes 301 of 303 tests and the coverage invocation
passes 304 of 306. The same two targets fail in both: Vision's `test_main`
runner and the worker library's native loader. The later integration includes
their scoped fixes. The partial coverage reports 449 scores above 30, 1,183
for review, and 345 missing measurements.
[OCI build](https://app.buildbuddy.io/invocation/f1564900-eaf5-4a70-9531-da58ee68eb91)
· [Lifecycle](https://app.buildbuddy.io/invocation/cbb27f04-572b-4d69-b99e-3ae7888bed24)
· [Core](https://app.buildbuddy.io/invocation/9d744d50-981b-46bf-925c-adbd918e4a60)
· [Partial coverage](https://app.buildbuddy.io/invocation/c18485b3-064a-4b0f-b82d-39a95b2b8e15).

`602239f72` reports 2,503 strict errors across 552 files, down 158
occurrences from `a95cef621` with zero new signatures. The nine frontend
targets, ten security regression targets, 87 Rust engineering targets and
architecture pass on the same revision. The checkout requires the full
replay with the updated dependency and browser lots.
[Typing](https://app.buildbuddy.io/invocation/9f55f8b8-d502-44ac-8a72-f42395c56483)
· [Frontend](https://app.buildbuddy.io/invocation/fa992c3b-78d5-40e2-8248-c5d8696dda20)
· [Security regressions](https://app.buildbuddy.io/invocation/febaa8d6-d533-47ee-a63e-5dfaf474273a)
· [Rust](https://app.buildbuddy.io/invocation/8e94a57d-cf3e-4c19-89e8-2175c15dde51)
· [Architecture](https://app.buildbuddy.io/invocation/9fe34902-fb87-4f63-936f-5ec49fed5066).

Since `3e356a9b4`, Registry owns the GOL authority configuration and external
type registry directly, and Gateway's `DocumentRetrieval` owns its index through
`Box`. Registry's public clone still works and now copies the two configurations.
Its production callers borrow them. The serving tasks still share `Registry`
and `DocumentRetrieval` at their independent lifecycle boundaries. No latency
or throughput change was measured for these ownership changes.
[Registry qualification](https://app.buildbuddy.io/invocation/2f4e8dcc-6804-4b0d-bf11-43f4d6513bf3)
· [Gateway qualification](https://app.buildbuddy.io/invocation/b5b3c5f0-045a-4f5c-9eb6-995563543ea8).

The compiler semaphore is the new shared Rust owner in production. Its owned
permit follows the worker into asynchronous cleanup and keeps admission bounded
until cleanup completes. The added Rust MPSC channel controls a test-only
blocking task. The existing Gateway conversation channel remains bounded at
256 chunks. It detaches slow subscribers while persistence continues, and the
subscriber can resume through `generationEvents`. Vision's serving task owns
the publication lifecycle, signals readiness with one event, and is joined
before replacement.

The independent libSQL queue benchmark used one WAL fixture at 1, 4, 16, and 32
producers. At 32 producers in the write workload, per-call p95 was 22.74–23.43 ms,
mutex wait was 21.98–22.29 ms, and dispatch to the blocking pool was 0.47–0.61 ms.
The serialized connection remains the limiting resource in this benchmark.
The mutex stays in place. Tests also establish durable completion after a
caller drops an in-flight call, idempotent replay, and rejection of a stale
completion after explicit cancellation.
[BuildBuddy benchmark and contract tests](https://app.buildbuddy.io/invocation/e7487c17-933e-4ba5-a193-27232e1cf6e5).

The isolated `filelock` 4.2.1 override aligns the two Python locks. Both
versions pass the same four BuildBuddy targets, including mutual exclusion
and reuse of a shared CPU cache across two processes. The durable update
`fda6c4578` declares `filelock>=4.2.1,<5` in the Galadril HippoRAG package
and resolves 4.2.1 in both locks. The same four BuildBuddy targets pass.
The standalone wheel declares the new range and its complete installation
plan resolves both the minimum and the default selected version.
[Reference](https://app.buildbuddy.io/invocation/913d106f-7caa-48f2-9dbb-92b61c11e651)
· [Override experiment](https://app.buildbuddy.io/invocation/74efdfe5-2312-4d36-96f2-62a13b7dcd2f)
· [Durable update](https://app.buildbuddy.io/invocation/e9e5b9b9-f4b4-4366-a7b8-3db3f559c065)
· [Standalone plan](https://app.buildbuddy.io/invocation/ae111a59-e46d-4004-80ef-6eb68aa11c1b).

Both previously failing core targets pass together on `17619107c` with
fresh test results. Rustdoc passes on that revision. Its strict report has
2,425 errors across 552 files, down from 4,358 on the starting revision.
The periodic assistant scenario passes in 899.3 seconds after authenticating
the two negative-case tenants before asserting the Pengolo refusals.
[Core regressions](https://app.buildbuddy.io/invocation/d99ad7a2-166f-4e1f-ab37-bce43d715860)
· [Rustdoc](https://app.buildbuddy.io/invocation/b085533f-1851-4839-8860-2c8a0fe94b72)
· [Typing](https://app.buildbuddy.io/invocation/e890545a-46df-43f9-a6db-f83c372e63d5)
· [Periodic assistant](https://app.buildbuddy.io/invocation/1af7da3b-dfa8-434f-9d11-86e0eaf8f4f6).

`0e267c2a6` includes the browser password-flow synchronizations and the FileLock
update. Its strict report records 2,335 errors across 553 files, 90 fewer
occurrences and zero new signatures since `17619107c`. Rust, frontend,
architecture, the ten security regressions and the image layout check pass.
All 308 tests in the attested complete coverage run pass. The report records
436 scores above 30, 1,198 in the review band, and 310 missing measurements.
The strict CRAP gate fails.
Core passed 304 of 305 tests. The Collector metrics listener answered before
the trace receiver accepted traffic. The fixture correction checks the OTLP
HTTP endpoint before sending the traced payloads. Its uncached Collector run
passes with the presubmit profile. The consolidated core, coverage, and strict
typing reruns use `f35539f3a`. Its strict report records 2,271 errors across
554 files, 64 fewer occurrences and zero new signatures since `0e267c2a6`.
Its 305-target core and 308-target coverage lanes pass. The coverage records
436 scores above 30, 1,198 in the review band and 312 missing measurements.
The two new misses were the Collector readiness helper and regression test.
The coverage query now explicitly selects the Collector integration target.
[Typing](https://app.buildbuddy.io/invocation/9fda78b1-2174-42dc-826b-7dd3dea114da)
· [Complete coverage and CRAP](https://app.buildbuddy.io/invocation/f1a18afa-0290-4ffc-b846-5c6735045ce8)
· [Core](https://app.buildbuddy.io/invocation/656e9ffe-fad0-4ff0-b27d-115f5b2d6389)
· [Collector](https://app.buildbuddy.io/invocation/13ad1a12-7915-432f-bd5c-48e05659bf42)
· [Core rerun](https://app.buildbuddy.io/invocation/47c85bea-af00-462a-9eca-8c0e6e43bbc2)
· [Coverage rerun](https://app.buildbuddy.io/invocation/6e447ef7-2f99-4688-9887-fe7b8a7e0782)
· [Typing rerun](https://app.buildbuddy.io/invocation/4dc6b867-1d1a-4d12-8c75-5abacdef0a35).

At `c585a3a40`, the strict report records 1,389 errors across 561 files, 882
fewer occurrences and zero new signatures since `f35539f3a`. The core,
four presubmit E2E shards and lifecycle have passing evidence across the
earlier checkpoints. The 14 OCI builds pass at `78eae9623`. The strict
typing and CRAP gates remain open at the consolidated level.
[Typing](https://app.buildbuddy.io/invocation/e9e32bb1-58ca-4bdc-b21a-a5cab96a6403)
· [OCI builds](https://app.buildbuddy.io/invocation/3147de48-693b-470a-b005-e847b3dd0a09).

Scribe redaction enforces the 128-page PDF limit before page editing, checks
parser page-count agreement, and reports malformed UTF-8 and RE2 values without
embedding payload details. The strict comparison on the same scope resolves
46 diagnostics without new signatures. PDFium accounts for the remaining 45
engine diagnostics, and 10 diagnostics remain in the test module. The first
lot's focused coverage records `_edit_pdf` at 43.08 and `_redact_pdf` at 55.33.
[PDF limits](https://app.buildbuddy.io/invocation/bf3052d0-2588-45ed-99a7-85eee80d60c5)
· [RE2 regression and consumers](https://app.buildbuddy.io/invocation/bce6112c-e02d-4157-a545-a96c76a7d8c1)
· [Typing](https://app.buildbuddy.io/invocation/3c1f802b-e433-4e94-8979-62b0f15a326b)
· [Focused coverage](https://app.buildbuddy.io/invocation/b29d3eef-d147-4abc-b7ea-df79cad86ba5).

Amarth validates DoWhy and EconML outputs before admitting them into the
domain. Bazel now declares the dynamically loaded EconML backend. The test
executes the real estimator on a synthetic effect and checks the estimate and
confidence. Nine qualification targets pass. Strict typing removes 22 of 28
diagnostics with zero new signatures. The six remaining findings concern
third-party declarations. The 17 measured estimation functions have a maximum
CRAP score of 10.024.
[Tests](https://app.buildbuddy.io/invocation/4cc7a2ea-5ab8-42cb-90a3-0b85223ab810)
· [Strict typing](https://app.buildbuddy.io/invocation/7315e24e-1132-43b0-b16c-da39f48d9289)
· [Focused coverage](https://app.buildbuddy.io/invocation/fb6bb5c1-ed85-41fe-a7d2-ed710b3e816d).

E2E support tests exercise the public transport boundaries, including OTLP
trace correlation and process cleanup. Strict typing removes 44 diagnostics
in the support and causal fixture files. All 152 support functions in the
qualification report are measured and at or below CRAP 30. The coverage of the
causal scenario depends on its separate E2E run.
[BuildBuddy support qualification](https://app.buildbuddy.io/invocation/bc044b34-de2b-4201-8b57-222d519f0f94).

Envoy's test fixture validates Docker and proxy response contracts, releases
containers after incomplete setup, and uses an explicit TLS context without
inheriting environmental proxies. The two instrumented Envoy targets pass,
and BasedPyright drops from 40 to zero in `test_proxy.py`. All applicable
functions in that file have a measurement and scores at or below 30.
[Envoy qualification](https://app.buildbuddy.io/invocation/2e6ef072-dcee-4c6b-a0b6-ca1d756aa5f4).

| Integrated lot | Focused evidence |
| --- | --- |
| GeoCLIP and OwlV2 | Native results are validated before publication. GeoCLIP bounds local image and GPS inputs and publishes the encoder pair together after loading. OWL validates query values and ONNX tensor axes. Both lots reach zero targeted BasedPyright diagnostics and have 19 measured functions each with no score above 30. Tests use CPU fixtures. [GeoCLIP](https://app.buildbuddy.io/invocation/419e2371-03f5-4c9b-ad86-1a31ccaa561e) · [OWL](https://app.buildbuddy.io/invocation/c5c07e04-bb56-4ff6-aae2-5f180a2fe486). |
| Plugin test contracts | The Utils pair removes 101 strict diagnostics and exercises concurrent replay, the tracking ceiling, and revocation. MCP deployment and legal tests remove 67 diagnostics and reject forwarded identity headers and error envelopes. [Utils](https://app.buildbuddy.io/invocation/83221714-033e-448c-a66c-bd88267d6c5c) · [MCP](https://app.buildbuddy.io/invocation/b152317c-5f25-4ab2-acbb-7341732ee9fd). |
| Compiler worker | Capture validates a bounded project while the JSON frame is alive. The frame is dropped before TeX opens a session. `run_with_status` moves from CRAP 182 to 30. Firecracker confirms no partial PDF on failure and joins the canceled worker before removing its workspace. [Worker qualification](https://app.buildbuddy.io/invocation/70555e77-a996-43fd-99a5-907086fa55ab). |
| GOL declaration export | Export handles record fields, roles, scalars and action signatures according to their respective approval rules. On the same Export and IFC targets, the dispatcher moves from CRAP 436.66 to 22.37 and coverage from 42.17% to 85.39%. All 14 functions are measured and at or below 30. [Reference](https://app.buildbuddy.io/invocation/bedd6850-5a18-44eb-9105-662f8c2e879c) · [Candidate](https://app.buildbuddy.io/invocation/e0bdcc70-4097-43e4-8c5b-afd798d16694). |
| Tracker shutdown | The blocking OpenTelemetry drain runs off the single-thread Tokio reactor. The regression reproduces the stall, and the tracker test holds 32 real captures, observes an identical pixel on saturation, then confirms drain. [Telemetry and tracker](https://app.buildbuddy.io/invocation/45e58706-2a9f-4660-aebc-95627f7be370). |
| PDFium boundary | The pinned ABI declares distinct document, page, text, object, and font handles and checks closed handles before use. The focused strict report removes 88 diagnostics across five files. It retains five findings outside that ABI. [Tests](https://app.buildbuddy.io/invocation/31a76742-2630-4a51-8525-f917a2716632) · [Strict typing](https://app.buildbuddy.io/invocation/18ec7ff7-a160-47cb-b654-1e8d3caa1fd6). |

### Typing, complexity, and Rust concurrency work in progress

The `f35539f3a` strict report lists 861 `reportAny` occurrences, followed by
unknown member or variable types and argument mismatches. The largest areas
are Scribe (584), E2E (421), inference (414), plugin tests (337), Amarth (150),
and Vision (90). Agents own disjoint runtime, adapter, or test groups. A
separate LibCST lot classifies reusable transformations and exercises the
existing typing tool on repeated cases. Handwritten boundary contracts and
typed test doubles establish what these transformations may safely apply.
The largest measured CRAP concentrations are Gateway (152), Dashboard
(97 across TypeScript and Vue), Vision (30), Scribe (28), Ontology (28),
and Utils (27). Gateway GOL, chat tools, Dashboard permissions and
administration, and Ontology export have separate qualification lots.

| Rust scope | In-progress ownership and concurrency review |
| --- | --- |
| Gateway | GOL leases, chat-tool outcomes, Pengolo request ownership, database adapters, and bounded conversation streaming have separate owners. Review the remaining server setup and adapters after these lots. |
| Registry | Review compilation snapshots, per-bucket locking, LakeFS visibility and deletion lifecycles, and shared caches. |
| Document Compiler | Compare libSQL queue variants on the same workload. Review startup/teardown, worker I/O ownership, and template admission as separate lots. |
| Ontology and Intake | Review local and remote publication state, and document Intake cache/snapshot ownership. Keep Intake changes proportionate to its replacement. |
| Telemetry and tracker | Review resource shutdown on the single-thread Tokio runtime, bound signal admissions, and exercise saturation and drain. |

The initial source scan covers 319 tracked Rust files. It identifies 99 files
with at least one lexical reference to the selected ownership, synchronization,
or runtime primitives. This is a worklist for reviewing ownership and lifetimes.
Benchmarks compare identical loads and tests cover cancellation, replay,
saturation, shutdown and tenant invariants as applicable. Shared primitives
with demonstrated independent owners retain their existing semantics.

| Concurrency decision | Evidence on the qualified scope |
| --- | --- |
| Registry mutation and GOL cache | LakeFS owns 64 bucket mutexes directly and releases them before cleaning up its private stage. A stale replay takes 0.79 ms instead of 124.03 ms on a loopback fixture with a 120 ms cleanup delay. Eight real simultaneous GOL reads now issue one S3 versioning probe. Cancellation hands admission to a follower; other tenant and package keys remain independent. [Replay before](https://app.buildbuddy.io/invocation/21a38ad0-0fa3-4f6e-a39c-1f0b1869863c) · [Replay after](https://app.buildbuddy.io/invocation/9046d249-c086-4ac0-8682-63bd20433f8f) · [Cold reads](https://app.buildbuddy.io/invocation/5c7325b3-bf90-47aa-9727-3157df5237ec). |
| Compiler queue | A two-reader WAL pool improves the 32-producer read-heavy fixture but does not consistently improve the write-heavy fixture. The shipped queue retains its mutex. Return the updated cancellation row directly and configure `busy_timeout` before WAL; the pinned libSQL probe changes 48 checkpoint-overlap reopen failures to zero. [Architecture comparison](https://app.buildbuddy.io/invocation/ee796163-4beb-4a2a-b761-5d5339acb19b) · [Reopen probe](https://app.buildbuddy.io/invocation/b6f9a318-aa5f-4115-945f-96951f905be2) · [Strict tests](https://app.buildbuddy.io/invocation/fe8c86d9-0d5f-44c8-b01c-07a7347e8ea5). |
| Compiler worker lifecycle | A native worker has one blocking owner from spawn through reap. A one-slot request channel transfers the wait request, and the admission permit outlives native cleanup. Firecracker confirms the real 60-second watchdog across the Tokio idle window. The rootfs installer stages and verifies bytes and modes before publishing while holding a volume lock, and moves from CRAP 210 to 12. [Watchdog](https://app.buildbuddy.io/invocation/5201f43f-1bbe-4610-8758-bdcad39009ba) · [Installer](https://app.buildbuddy.io/invocation/17daabca-cde2-4e4d-b1eb-92adb49fb273). |
| Gateway streaming and PostgreSQL | The 256-item conversation queue stays bounded. Active readers receive complete synthetic bursts (384 instead of 256 items), while detached readers recover through replay. Timer and capacity contracts move `ask` to 26.18 and persistence to 23.32. Pengolo avoids an extra SELECT under lock. IAM database-only changes use transaction locks, keeping the session lock for ordered external projections. [Streaming](https://app.buildbuddy.io/invocation/ff21c525-b2fe-4760-993f-6dff01bea6b5) · [Pengolo](https://app.buildbuddy.io/invocation/f58136a3-a446-4c40-b0cf-49f45733ff8c) · [IAM](https://app.buildbuddy.io/invocation/f5bddf6c-28d6-4539-8f7a-114a851a78b3). |
| GOL storage | A disk cache admits at most eight blocking operations and retains each permit until the I/O resolves. Under synthetic cancellation, 128 requested writes produce eight jobs and median drain falls from 25.54 to 1.78 ms. RustFS publication reuses one post-listing manifest snapshot and makes five reads into one for the fixture; provenance and CAS checks pass. [Disk cache](https://app.buildbuddy.io/invocation/61682465-aadc-468e-86fd-920fb70b1330) · [Publication](https://app.buildbuddy.io/invocation/9965b352-169d-47b8-9191-96fcb08996f1). |

#### Consolidated strict checkpoint

On `9981091af`, BasedPyright analyzed 577 files and reported 371 errors. The
preceding 572-file checkpoint reported 541. Comparing repository-relative
path, rule, and diagnostic message gives 170 removals and no new signatures.
Rustfmt, Clippy, and Rust compilation passed on the same revision. The focused
Scribe regression suite also passed. [Typing](https://app.buildbuddy.io/invocation/b5d3d82c-320c-4f79-9079-364c15381247) ·
[Rust](https://app.buildbuddy.io/invocation/7d493383-7c74-49d4-b204-579b36fb1a26) ·
[Scribe regressions](https://app.buildbuddy.io/invocation/73aa5a5c-8310-4dbf-ba7d-3bd49e7ec1c0).

The preceding coverage collection ran 317 of 318 targets successfully and
reported 424 scores above 30, 1,198 in the review band and 296 missing
measurements. The failed dashboard target waited for a live draft request
that completed after the locator deadline. The regression now synchronizes
with the request for the exact authorized draft. The complete instrumented
Chromium target passed 26 scenarios with one optional Tectonic scenario
skipped. A new workspace coverage collection is pending. [Partial workspace
coverage](https://app.buildbuddy.io/invocation/7b86d38e-48f5-4b40-9f56-5a44af189aa2) ·
[Chromium coverage](https://app.buildbuddy.io/invocation/2574668b-2d7e-4bcf-911f-cb286c9eb91a).

Python coverage exporters now use the same coverage.py 7.17 arc identities.
The paired Pipeline and Vision probe keeps 222 logical arcs, 167 hit. Two
uncached runs produced identical LCOV and the Vision coverage gate passed.
The reader rejects mixed formats for a file. The Compiler RustFS object
fixture is selected for workspace collection after targeted runs measured
all ten adapter functions with a maximum CRAP of 8. [Python exporter
probe](https://app.buildbuddy.io/invocation/d6f0c863-d541-479f-83a1-407b839d1293) ·
[Compiler RustFS](https://app.buildbuddy.io/invocation/23b72440-5cf2-4bf8-922f-91f8f57d0997).

| Additional Rust decision | Qualified evidence |
| --- | --- |
| Compiler host | Bind the listener before leasing work, then drain the Tonic server and worker under one 30-second budget. Native process cleanup and telemetry export run outside this drain budget. The first service error survives cleanup. Real Tonic watch, delayed worker cancellation and primary error tests passed. [Tests](https://app.buildbuddy.io/invocation/15cf0fbe-4c23-436b-84c7-e7d308d40257). |
| Compiler object storage | Bound streamed artifacts to 16 MiB and verify replayed bytes. Purging 32 versions uses four RustFS requests instead of 35. Delete markers are removed individually to preserve partial-failure recovery. [Paired fixture](https://app.buildbuddy.io/invocation/572e345e-719a-4a50-9723-b0c53c25d798). |
| Gateway state decoding | Consume SQLx rows as they are decoded after the tenant transaction commits. A PostgreSQL fixture confirms that cancelling a lock-blocked read releases both connections without residual tenant context. The isolated 50-row model reduces peak RSS from 27.52 to 15.75 MiB when each row has a separate block. The all-rows-shared case stays at 26.72 MiB. [PostgreSQL](https://app.buildbuddy.io/invocation/b8f662eb-4534-4dde-830f-f573026810a1). |

The earlier single-run presubmit hit BuildBuddy's one-hour remote-run limit
before returning a test verdict. Subsequent coverage and test checkpoints
retain their own scope and receipts. [Runner timeout](https://app.buildbuddy.io/invocation/4459bf62-05bc-4834-ab78-b73df4e26754).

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

### Published stack checkpoint

Draft PR #194 captures the signed checkpoint `054081d2a` above #192.
BuildBuddy passed its targeted strict Rust, architecture, redaction and
document-template checks with the lockfile in error mode. A recursive
Gateway coverage collection and Rustdoc build were submitted against
that exact published content before the next local edit.

Reviewed upload key construction in `domain/storage/key.rs`. The
case-insensitive device-name check now borrows ASCII bytes. The
secondary filename check uses the library predicate instead of
allocating an equivalent sanitized string. Both checks retain the
previous rejection rules, including the 255-byte filename boundary.
The tests add mixed-case device names and adjacent length limits.

- [Checkpoint CRAP capture](https://app.buildbuddy.io/invocation/f5d1e447-f5bd-41e3-9a2d-ebe7d000f7af)
- [Checkpoint Rustdoc](https://app.buildbuddy.io/invocation/845c5b7f-f1e4-4d1f-8787-50f0bb844353)
- [Upload key compatibility](https://app.buildbuddy.io/invocation/f0d84a96-7f99-4fcd-aba8-941def797882)

Upload preparation now borrows the validated group and filename from the
request. The validated descriptor keeps those fields private and owns
only the derived audit key. Authorization, staging scope checks and the
promoted object's nonce-qualified key consume the same validated values.
The domain test asserts pointer identity for both borrowed components.
Staging and IAM also reuse the borrowed group validation. Review of the
remaining storage adapters and complete upload lifecycle stays open.

Rustdoc passed on the published checkpoint.

- [Upload key and GOL promotion tests](https://app.buildbuddy.io/invocation/b72b396a-0306-4918-9864-b702f3c275b4)
- [Gateway engineering and architecture](https://app.buildbuddy.io/invocation/9742b3af-e6c9-485a-8c40-b29421d2e16f)

Upload promotion now reuses the borrowed nonce from the staging scope
check. It no longer splits the same key a second time. The denial fixture
covers tenant, owner, group, invalid nonce and trailing segments and
checks that rejected requests neither probe storage nor mint an ingress
receipt.

- [Upload contract validation](https://app.buildbuddy.io/invocation/5c1efb63-8550-4480-b58b-8652457bb6d0)
- [Gateway engineering and architecture](https://app.buildbuddy.io/invocation/9b52a1a6-7ec1-42c0-acb4-8f647c82e817)

The published checkpoint coverage completed on BuildBuddy. The verified
report contains 1,556 production-source entries (950 below 10, 294 from
10 through 30, 153 above 30, 16 missing, 143 not applicable) and 42
colocated test entries (34 below 10, six from 10 through 30, one above
30, one not applicable). The comparable earlier production snapshot
had 159 blocking and 17 missing entries. GOL effect authorization and
chat-tool dispatch remain the largest blocking functions.

Started reviewing delegation and generation scope reconstruction in
`application/usecases/chat_tools.rs`. Both authority paths now
deserialize context directly from the borrowed generation JSON. The
persistent capability path moves the generation owner after authorization.
Live authorization and missing-context behavior are unchanged. The
dispatch branches still need direct coverage.

- [Strict Rust validation after scope ownership changes](https://app.buildbuddy.io/invocation/7c287e9e-044e-495e-a89b-fc21d55c5856)

MCP grant authorization now has its own entry within the chat-tools use
case. It resolves the delegated token and revalidates the parent
conversation or Pengolo generation without entering ordinary tool
dispatch. The extraction preserves the existing verification and
telemetry order. Direct end-to-end coverage of these authority branches
is still needed beyond the delegation and workspace contract tests.

- [Chat tool and MCP contract tests](https://app.buildbuddy.io/invocation/5839309f-f562-49e8-a852-630974cdd1e1)

GOL metadata selection now returns the matching target directly after
its lookup in the Registry binding. Explicit selection no longer
iterates and filters the entire binding; complete selection preserves
the existing sorted traversal. The regression checks the singleton
iterator and continues to reject unknown targets.

- [Worker metadata selection tests](https://app.buildbuddy.io/invocation/dde8a9bc-fc45-4a65-95c0-f05df2dbfe8b)

Worker metadata now reuses the already rendered symbol property names
and types instead of cloning type references and rendering each type a
second time. The authorized field set and role metadata still come
from the same reader-pinned description. The host tests cover adjacent
metadata contracts; direct coverage of the full archive projection
remains open.

- [GOL host tests after metadata projection reuse](https://app.buildbuddy.io/invocation/87c1cae0-5aa2-4005-a1de-9f1b3b39edb3)

Worker metadata passes the checked root access from description to
schema export and moves the root field selection into the response after
export. It no longer reconstructs access or clones the selected set.
The archive liveness check and the distinction between withheld,
unavailable, and failed projections stay in their original order.
The earlier chat scope ownership change passed strict Rust validation.

- [GOL host tests after projection ownership changes](https://app.buildbuddy.io/invocation/f59bc78c-6873-4ee1-b8a2-9dd13a4a2a86)

Reviewed named-type selection in `application/usecases/gol/snapshot.rs`.
Projection now groups requirements by borrowed owner in one pass instead
of scanning every route for each owner. Ordered maps and sets preserve
ordering and deduplication, and a symbol-only requirement still creates
an empty member selection. Unsupported targets still fail before any
selection is exported. Direct coverage of the full archive projection
remains open.

- [GOL snapshot and worker tests](https://app.buildbuddy.io/invocation/f8f6e78b-23e9-4517-acc6-05cfb54bd53c)

Reviewed snapshot preparation through resource identity construction.
The resource map now borrows its ordered keys from the requirement
routes; only the instance construction owns an owner reference. Tenant,
metadata versus data scope, revision and unsupported-attribute checks
retain their original order.

| Additional port reviewed | Disposition |
| --- | --- |
| `embedding_generator.rs` | Fixed-width vectors already constrain dimension at the application boundary. Numeric validation belongs to the adapter that decodes the external provider response. |
| `user_directory.rs` | The three status variants preserve the distinction needed by identity verification. Tenant and user are mandatory on each read. |
| `upload_store.rs` | Finalization borrows trusted metadata and binds the copy to its staging revision. Keep storage and admission as distinct ports. |
| `federation.rs` | Persistence is tenant-scoped and publishes approved mappings atomically. The application port currently imports its configuration from authentication; ownership merits review with the federation workflows. |
| `email.rs` | Actor and tenant are explicit; the delegated flag and opaque JSON still need review against the typed provider contracts and existing callers. |

- [GOL snapshot validation](https://app.buildbuddy.io/invocation/b007dcbb-d964-4d9c-bbda-054fb8ad9c8c)

Reviewed the federation persistence adapter's tenant transaction and the
configuration publication path. Role existence checking is now one
parameterized database query for any nonempty mapping set, down from
one per mapping. The predicate still requires every role to be active
within the same tenant. The transaction, advisory locks and opt-in
checks are preserved. The rollback fixture now verifies two roles are
created or rolled back together. The round-trip reduction follows from
the query count; execution timing is unmeasured.

- [Federation persistence and policy tests](https://app.buildbuddy.io/invocation/40c19582-0eab-49d9-855f-b3ac0be94d45)

Reviewed federation configuration and claim matching across the application
port, GraphQL administration, SSO use case, PostgreSQL adapter and login
workflow. The application previously obtained its policy type from the
authentication module. The domain now owns the configuration and the
verified-claim matching policy. The standalone policy tests exercise that
domain code directly. Administration and login retain the same JSON shape,
claim limits, reserved roles and reconciliation behavior. Validation still
runs on external input and before publication.

Reviewed the PostgreSQL user directory read against the IAM migration.
The primary key guarantees at most one row for the requested tenant and
user. The query now decodes the non-null status as a boolean scalar and
omits the redundant limit. Transaction-local tenant context, soft
deletion and the three possible user states are preserved.

- [Federation domain policy, strict Gateway and auth fixture build, architecture](https://app.buildbuddy.io/invocation/f7cc8881-b68f-433a-b531-9906933bad77) (passed).
- [Gateway engineering and architecture checkpoint](https://app.buildbuddy.io/invocation/9b52a1a6-7ec1-42c0-acb4-8f647c82e817) (passed before the federation domain move).

Reviewed the email application port, outbound Utils adapter, GraphQL
consumer, delegated chat consumer and standalone bridge tests. The
callers now name their authority, and the adapter retains the delegated
operation allowlist and existing wire header. GraphQL maps typed
service rejections to its existing public codes, independently of
diagnostic context. The private callback still checks the bridge
credential through the port. The provider owns the operation payload
schema.

- [Email error contract regression, test-only revision](https://app.buildbuddy.io/invocation/98db4b23-bcd9-4a97-a8f1-1f76731bbe36) (expected unresolved type, E0432).
- [Email bridge tests and strict Gateway build](https://app.buildbuddy.io/invocation/1de28e28-ba54-4217-a7ea-e256434820ea) (superseded).
- [Email bridge validation including private callback authentication](https://app.buildbuddy.io/invocation/1bebd526-ebc9-4054-af90-bab67dfe785f) (bridge tests passed; strict lint rejected a blank line after Rustdoc).
- [Email bridge tests and strict compilation after Rustdoc correction](https://app.buildbuddy.io/invocation/667d1bb9-62d3-4eb5-80e0-f813783e5a89) (strict compilation identified four remaining workspace consumers).

Reviewed the private mail authorization and ingestion HTTP handlers.
Both borrow the same credential and actor check. Ingestion previously
constructed an authorization HTTP request and discarded its JSON response.
The shared check returns unit and borrows the tenant and user. The header
reader rejects missing, duplicate and non-text values without allocating a
collection. The regression test exercises those cases.

Updated every workspace mail operation to pass a named authority.
Draft and tool operations use delegated authority; an MCP send following
independent user confirmation uses user-authorized authority. Provider
wire values and revision checks are preserved.

- [Callback test before workspace consumer migration](https://app.buildbuddy.io/invocation/bb2f5f59-8d14-42af-bb3c-de2b11244747) (superseded).
- [Mail bridge tests and strict compilation after workspace migration](https://app.buildbuddy.io/invocation/9df74dcf-0de4-42e4-946e-ec87cd681bb7) (passed).
- [Private callback regression and strict Gateway build after workspace migration](https://app.buildbuddy.io/invocation/9de3f095-0c23-4b16-81e7-4130eb4b7fcd) (passed).

Reviewed the private compiler callback and both delegation routes through
workspace and persisted generation authorization. They now borrow the
deserialized template policy from the same request. The callback no
longer clones template identifiers before route selection, and tuple
construction borrows the tenant until it creates owned access records.
Binding, tenant checks, project checks and fallback order remain intact.

Reviewed MCP HTTP header cardinality, OAuth expiry and request context,
and the SSO enrollment credential boundary. MCP already rejects duplicated
identity headers and caps delegated lifetime. Enrollment already rejects
duplicate credentials and is gated separately from tenant administration.

- [Compiler delegation tests and strict Gateway build](https://app.buildbuddy.io/invocation/10325df7-55d8-480c-a6df-315833c3d47b) (submitted).

Extended the tenant-scoped pgvector fixture to check equal-distance
pagination with a modality filter. It now captures before-and-after
execution plans and buffers for both tenant lookup predicates with the
same vector and page window. The indexed document path still needs its
own BM25 and DiskANN execution-plan evidence.

Reviewed the document candidate read against the extension index DDL.
Semantic-only requests no longer construct unused lexical SQL. The
vector join's tenant, unit and revision predicates are expressed once
in the inner join. Candidate order and scope are preserved.

- [Pgvector modality pagination and paired execution plans](https://app.buildbuddy.io/invocation/c8aea585-488e-42a5-81c8-3edac8a5f25a) (submitted).
- [Document candidate and tenant isolation tests](https://app.buildbuddy.io/invocation/e97544a3-604f-426c-be57-4f5d5f679ba4) (submitted).

The initial pgvector EXPLAIN harness failed to compile under SQLx's
dynamic SQL boundary. Its four fixture-owned SQL variants now use the
same audited SQL wrapper as the document adapter. Query vectors, tenant,
modality and pagination values remain bound parameters.

- [Pgvector execution plans after SQLx correction](https://app.buildbuddy.io/invocation/f6d604df-2716-4ec7-96ca-32aa76de9ac0) (passed).
- [Document candidate tests after SQLx correction](https://app.buildbuddy.io/invocation/9cf26eb2-abb4-4a1a-a3fa-0fb725fec03b) (submitted).

Reviewed the Gateway composition root's background task lifecycle. Both
listeners now bind before indexing or cleanup runs. The listener scope
owns both periodic futures and drops them before flushing telemetry when
serving ends. Indexing still skips missed ticks and retains durable lease
recovery. This change covers server-future return and startup failure.
OS-signal draining and end-to-end shutdown behavior remain unverified.

- [Gateway maintenance regression](https://app.buildbuddy.io/invocation/5f6034c6-63b9-4c82-8acb-4be8ea457cd5) (submitted).
- [Strict Gateway build and architecture after lifecycle change](https://app.buildbuddy.io/invocation/7e062d26-3c06-412e-bcb9-68d773fca15c) (passed).

Reviewed the index job failure transaction against the claim and renew
paths. Previously a stale lease could fail to release the job but still
mark the document failed based on the current job's attempts. A failure
now publishes only if the same transaction released that lease at attempt
eight and the source checksum still matches. Other attempts use one
database statement for lease release and backoff. The regression invokes
a stale failure while the current job is on its final attempt.

- [Stale index lease regression before the fix](https://app.buildbuddy.io/invocation/c4b24779-8f01-4463-aa3b-ae2e5a60a3ec) (submitted).
- [Index lease regression after the fix](https://app.buildbuddy.io/invocation/39b5e92c-8e8e-436e-b980-771e6c6e6888) (passed).
- [Strict Gateway build and architecture](https://app.buildbuddy.io/invocation/d5bb0ac5-f6bb-46f5-b214-368c11d780cb) (submitted).

Reviewed bounded indexing dispatch and the PostgreSQL claim protocol.
Each of the two slots now acquires its own lease immediately before
running it. A failed claim no longer abandons a lease acquired by its
peer, and a tenant's batch error no longer prevents subsequent tenants
from being polled in the same tick. The scheduler continues to drain each
batch and the tick reports its first error. The database regression runs
two competing claims against a single eligible document.

- [Concurrent lease acquisition and failure regression](https://app.buildbuddy.io/invocation/564dc80c-db6a-4658-9886-a9ca7563a656) (passed).
- [Bounded scheduler and renewal tests](https://app.buildbuddy.io/invocation/b0c1856c-e8fa-43ed-8ded-797eb4851283) (submitted).

Reviewed the database maintenance selectors and their migration contracts.
The index inventory excludes exhausted attempts, future retry deadlines
and active leases before grouping. Its minimum effective deadline plus
tenant ID gives a total order. The retention query also uses the tenant
ID to break equal minimum deadlines. Extended the real PostgreSQL fixture
with one tenant for each exclusion. The inventory scope sees job metadata
only; source readiness and checksum are rechecked inside each tenant's
claim transaction. Prolonged saturation by unclaimable sources remains
unmeasured.

Reviewed the database library notification lifecycle. The shared handle
owns a dedicated LISTEN session and aborts it when the last pool facade
drops; a single-connection transaction pool remains available to callers.

- [Maintenance selection and exclusion regression](https://app.buildbuddy.io/invocation/97526446-9590-44cb-8ca0-be4f938ba41c) (passed).
- [Standalone bounded scheduler tests](https://app.buildbuddy.io/invocation/c9d49224-0d75-47c4-815a-d68ea4e21a73) (passed; the parent invocation also runs the Gateway renewal tests).

Reviewed the Pengolo library notification port, PostgreSQL listener,
authorization filter and GraphQL subscription. The subscription now
filters unrelated changes before checking library access. A periodic
check uses a fixed cadence, with priority over pending notifications,
so unrelated traffic cannot trigger permission I/O or reset the timer.
Matching invalidations and lag-triggered resyncs still pass live access
checks before reaching clients. The database test covers commit delivery
and scope isolation; subscription behavior under sustained cross-tenant
traffic remains unmeasured.

- [Library notification regression and strict Gateway build](https://app.buildbuddy.io/invocation/e7153ac6-bcd8-4631-86a7-e0b36fdd93dd) (submitted).

Reviewed generation replay from the PostgreSQL sequence cursor through
the GraphQL subscription. The database and subscription now share the
bounded page size. The subscription decodes each replay once and uses
the typed status and last sequence to decide whether to yield or stop.
After a full page that advances the cursor, it requests the next page
without waiting for a notification. Partial pages retain the existing
cross-replica reconciliation wait. A dedicated subscription test across
multiple durable pages remains open.

- [Pengolo replay persistence tests and strict Gateway build](https://app.buildbuddy.io/invocation/0dce69ec-bc31-40ed-bf38-b3e7e5cae9e2) (submitted).

Extended the Pengolo persistence replay fixture past one page using
normal event appends. It checks ordered contiguous sequences on the
first page, exclusive resume through the terminal event on the second,
and cross-tenant isolation for both durable and temporary generations.
This covers the storage cursor contract; a live GraphQL subscription
test for immediate page draining remains open.

- [Pengolo replay page boundary and tenant isolation](https://app.buildbuddy.io/invocation/71e66f9c-fba2-417b-8cde-cd232e3235bc) (submitted).

The paired modality test passed. Both text-filtered plans used
`Seq Scan → Result → Sort → Limit`, with 3,433 shared hits and zero
reads in both cases. Unfiltered plans used the same nodes with 3,436
shared hits and zero reads. The cosine HNSW index was unused for L2 in
all four plans. Single execution samples before/after were 4.752/4.073 ms
for text and 5.522/5.934 ms unfiltered. These samples establish plan and
buffer behavior on the fixture; production latency and document BM25
and DiskANN plans remain unmeasured.

Reviewed Pengolo output appends under the generation row lock. Content
fragments now extend the existing response string in place; activity
metadata and email proposal handling share one parse. A terminal command
allocates only a sequence number and borrows the event's content. The
existing transactional cursor, idempotency, terminal handling and output
limits remain in place. Allocation changes follow from the code path;
the append path has no comparative timing measurement yet.

- [Pengolo append and replay regression with strict Gateway build](https://app.buildbuddy.io/invocation/48d62210-578c-49b0-99bf-51fc6d925895) (submitted).

Reviewed Pengolo output callback error reporting and retry policy. The
application attaches a typed stage to callback failures. The HTTP adapter
reads that stage directly instead of formatting and scanning the error
chain up to four times. It retains the allowlisted telemetry values,
redacted response and classification of transient dependency failures.
The existing retry test now checks that typed context and the underlying
SQL error remain available together.

- [Callback error and retry tests with strict Gateway build](https://app.buildbuddy.io/invocation/2e6c1c6a-a370-43a5-9fd7-e3fad64fd604) (submitted).
- [Strict Gateway build for the replay change](https://app.buildbuddy.io/invocation/7ce56af1-b8ef-4b99-a2a9-fd60507a4107) (passed; persistence tests run in a separate child).

Reviewed the private Scribe event and tool callback ingress against the
Scribe producer. Both endpoints now require one nonempty Bearer
credential. The existing producer sends empty heartbeats at sequence
zero; Gateway now rejects mismatched heartbeat sequences and payloads
before generation lookup. Internal negative terminal commands remain
available to the application, while the HTTP callback rejects them.
Regression tests cover the header and sequence boundaries.

- [Callback credential and sequence regression tests](https://app.buildbuddy.io/invocation/30590cff-acd4-4997-8ade-a2998db6e4d6) (submitted).

Reviewed the reply affordance during overlapping generation reads. A
terminal output event can commit after the generation snapshot. The
replay already gave the committed terminal event precedence for status,
but calculated answer authority from the earlier snapshot. The
projection now uses the same effective status for both fields. The
regression checks an active owner and a terminal event overlapping a
running snapshot.

- [Replay projection regression and strict Gateway build](https://app.buildbuddy.io/invocation/1d904833-b4c3-4c2f-87f2-2f8cb6720f2f) (submitted).

Added an extension-backed document plan fixture using the Galadril
database image, production migrations and the tenant-scoped application
role. The fixture creates 1,024 passages and 1,024-dimensional embeddings
with repeated scores, and requires both extensions. It captures matching
before/after BM25 and passage DiskANN plans, buffers and timings for the
same projection and candidate limit. The fact-vector path and production
performance remain open.

- [Document BM25 and DiskANN execution plans](https://app.buildbuddy.io/invocation/c112b412-c7f1-494e-8687-1049e83b7e5b) (submitted).

Extended the indexed document plan fixture to include two fact vectors
per passage. Identical embeddings for facts within a passage exercise
the last tie breaker, the fact ordinal. The same run now measures six
plans: BM25, passage DiskANN and fact DiskANN before and after the
deterministic ordering.

- [Paired plans for BM25, passage vectors and fact vectors](https://app.buildbuddy.io/invocation/79507d0b-fd51-43bd-bf81-ad93daa50c38) (submitted).

Reviewed the ordinary conversation replay separately from Pengolo. Its
PostgreSQL sequence is unique within tenant, conversation and generation,
and the cursor is exclusive. Authorization previously loaded the full
conversation, all message payloads and their attachments on every replay
page. It now fetches only the generation's evidence from the live user
message under the same tenant and actor checks. The evidence permission
checks still precede event loading. The fixture checks access for the
initiator, a different actor and a different tenant. Runtime savings
have not been measured on long conversations.

- [Conversation replay provenance and PostgreSQL regression](https://app.buildbuddy.io/invocation/928016f5-6140-450a-a176-57bb69bb74e9) (passed).

Reviewed source loading and initial parsing in the document index worker.
SHA-256 is now computed while reading bounded chunks and reused for the
parser checksum. The parser request owns the encoded source buffer.
Public images encode the source once and retain a copy for embeddings;
the raw source is released before parsing. Resumed non-image documents
still avoid fetching source bytes, and private documents still request
pseudonymized parsing without image enrichment. Relative timing and
peak memory for large image requests remain unmeasured.

- [Document worker and scheduling tests](https://app.buildbuddy.io/invocation/0d8846a3-1c42-44ad-a749-81fd68b88f0d) (submitted).
- [Strict Gateway build and architecture](https://app.buildbuddy.io/invocation/2b7ec7ea-51f1-4bda-b7ce-a0b87b474dcd) (submitted).

Reviewed preparation of document embedding batches. Passage text now
borrows from the indexed unit until the request is serialized. Only the
composed fact text requires an owned string. Candidate order, image
slots, chunk limits and feature ordinal mapping are preserved. This
removes one intermediate passage copy per embedding request; the JSON
transport still owns its serialized request.

- [Strict Gateway build and architecture for embedding preparation](https://app.buildbuddy.io/invocation/6c47d4fd-c332-4960-a7ba-654ccca5550b) (submitted).

Reviewed the single-passage extraction contract. The worker now handles
one passage directly and verifies the returned identifier without
allocating a duplicate-detection set. The shared domain validation
bounds relationship count and text before sending facts for embedding,
and continues to protect persistence callers. Regression cases cover
the eight-fact boundary and blank relationship fields.

- [Document facts and indexing domain tests](https://app.buildbuddy.io/invocation/d2c9b3c0-76ef-4f95-99a3-209f15aee602) (submitted).
- [Strict Gateway compilation and architecture](https://app.buildbuddy.io/invocation/d5107e2f-61d2-4daa-b2a0-c337d43077e1) (submitted).

The indexed document plan fixture passed. The stable order adds an
Incremental Sort in all three pairs, retaining the BM25 and DiskANN
index scans. Each sample used zero shared-buffer reads.

| Candidate query | Index retained | Shared hits before → after | Execution ms before → after |
| --- | --- | ---: | ---: |
| BM25 | `retrieval_units_bm25` | 38 → 76 | 2.231 → 4.285 |
| Passage vectors | `retrieval_features_1024_diskann` | 18,890 → 18,704 | 30.200 → 29.978 |
| Fact vectors | `retrieval_features_1024_diskann` | 3,017 → 3,036 | 4.752 → 4.644 |

The samples are single executions on a synthetic corpus. In particular,
the extra lexical work at a tied cutoff merits a representative corpus
measurement before drawing a production latency conclusion.

- [Six indexed document execution plans](https://app.buildbuddy.io/invocation/79507d0b-fd51-43bd-bf81-ad93daa50c38) (passed).

Simplified worker embedding preparation after verifying the single-passage
and eight-fact bounds. One request sends passage text first and at most
eight fact strings. Ordinals derive from the same order, starting at -1.
This removes the intermediate positions vector and unreachable chunking
while keeping image input on the passage only.

- [Document worker and image alignment tests](https://app.buildbuddy.io/invocation/452a5d07-0bac-4003-8625-29cff6252b16) (submitted).
- [Strict Gateway compilation and architecture](https://app.buildbuddy.io/invocation/77cc77e8-2676-49a1-84ef-6ca3e3679d8f) (submitted).

Reviewed GOL source-transfer instance construction in the authorization
batch. The source-object digest is shared lazily within the batch;
concrete effects do not compute it. Transfer-specific hashing still
uses the same target, destination and purpose tuple. The generated
instance identifier and its policy and provenance checks retain the
existing format and semantics. CPU savings follow from the number of
hash operations; wall-time impact is unmeasured.

- [GOL host, receipt and effect-scope tests](https://app.buildbuddy.io/invocation/84fd7853-abaf-4d44-83d9-1d849a975e2f) (submitted).
- [Strict Gateway compilation and architecture](https://app.buildbuddy.io/invocation/5541c862-5de9-442e-b1b6-18f839c3f2af) (submitted).
- [Standalone document scheduler tests](https://app.buildbuddy.io/invocation/61ce24d3-7297-4d8c-aaf9-e69f52c4c6f6) (passed).

Reviewed ownership of authenticated effect-receipt dependencies. After
the dependency rechecks, the verified receipt transfers its owned set
to the worker instead of cloning every dependency under the mutex.
Subsequent checks retain the verified flow and still require its presence
for provenance-sensitive destinations. Recheck ordering, cache
invalidation and lock boundaries are preserved.

- [GOL host, receipt and effect-scope tests after ownership change](https://app.buildbuddy.io/invocation/263b9f35-f4ea-4722-8c8e-92e155bf2cfd) (submitted).
- [Strict Gateway compilation and architecture](https://app.buildbuddy.io/invocation/4a169c05-04ad-4a07-9d29-bae4cdeeeac0) (submitted).

Reviewed admission bounds and field selection for GOL effect batches.
The request validates the batch size and the selective-read contract
before acquiring a worker boundary. Tests include empty and oversized
batches. Explicit projection now checks field existence and uniqueness
in one pass using a pre-sized set. Field order, receipt requirements
and error messages are preserved.

- [GOL runtime bounds and projection tests](https://app.buildbuddy.io/invocation/5ff184a4-2b6f-4bd9-abb9-632339e49454) (submitted).
- [Strict Gateway compilation and architecture](https://app.buildbuddy.io/invocation/9e67fa0f-28e7-4a40-beb8-a8fd76709018) (passed).

Reviewed field-route construction in GOL effect authorization. Reading
and writing a field now build the final route directly instead of
cloning and replacing the original target. The resolver reuses one
rendered field key across the pinned and current read checks. Both
archives remain subject to their own lifetime and policy checks.
Explicit requested read fields keep their existing bound of 128;
implicit reads follow the signed record's fields and the archive
authorization contract.

- [GOL field-route, receipt and effect-scope tests](https://app.buildbuddy.io/invocation/4762ba90-b062-4754-b082-2c768685c497) (submitted).
- [Strict Gateway compilation and architecture](https://app.buildbuddy.io/invocation/fb331bfe-3d4c-40c8-88de-e2060b1fe174) (submitted).

Reviewed the write observation and active archive remapping paths.
Observation still adds the corresponding read checks and contributes
their flow before releasing any effect. When the active definition
differs from the pinned reader, the access now uses the resolved target
and owner directly. It avoids cloning the pinned route and owner only
to overwrite them. The tenant, logical instance, operation, destination
and purpose are preserved across the remap.

- [GOL host tests after active archive remapping](https://app.buildbuddy.io/invocation/4cf669f0-7c8c-4fd0-a40c-8de61f17a279) (failed to compile, E0283).
- [Strict Gateway compilation and architecture](https://app.buildbuddy.io/invocation/12a3f7ef-468d-44a8-b333-e59309f294db) (failed to compile, E0283).

Reviewed receipt issuance after effect authorization. Batches that
require no receipt now return one empty receipt slot per effect after
the dependency budget check. They avoid rendering the archive generation
and walking the checked roots a second time under the dependency lock.
Write and broker handoff receipts still use the same lineage and
dependency set and follow request order.

- [GOL host and receipt tests after issuance cleanup](https://app.buildbuddy.io/invocation/cc4a9696-ebe4-40f9-b162-29bc71299364) (submitted).
- [Strict Gateway compilation and architecture](https://app.buildbuddy.io/invocation/f956f73f-c691-42c4-b020-404fad6be349) (submitted).

The GOL active-archive build caught an ambiguous conversion when
creating a field route. The route constructor already accepts the
typed field target, so the redundant conversion has been removed on
both the read and write paths.

- [GOL tests after field conversion correction](https://app.buildbuddy.io/invocation/e1512eda-3a1b-4a9d-97ff-323dc58304d4) (submitted).
- [Strict Gateway build and architecture after correction](https://app.buildbuddy.io/invocation/0120b3e3-ad9e-41b0-ade1-bf3ffe376e7f) (passed).

Rechecked both PostgreSQL entity-state reads against Vision's observation
key. The tenant is fixed by the predicate and RLS, and the ordering
contains the remaining primary-key fields: event time, entity and event.
The additional type key preserves the existing type-first tie contract.
Both timestamp ties and failed decoding already have targeted fixture
coverage. Offset semantics remain subject to concurrent inserts.

Reviewed causal-result lookup against the Vision table key and target
index. Exact replay now queries the tenant-qualified cache key directly
and retains the target and success predicates, without ordering a
unique result. Latest lookup keeps timestamp and cache-key ordering.
The optional-table path closes its read transaction explicitly. The
fixture also covers a missing exact key. The before/after plan on
representative causal data remains unmeasured.

- [Causal latest and exact replay PostgreSQL tests](https://app.buildbuddy.io/invocation/0509a726-33cb-41ce-8f16-edaa65c6beec) (submitted).

Added a paired causal lookup fixture with 8,192 synthetic rows and the
Vision target index. It records plans, buffers and execution time for
the previous optional-key statement and the two specialized statements.
Both exact and latest lookups are measured under the same tenant role
and PostgreSQL settings. The existing correctness assertions run before
adding the measurement data.

- [Causal exact and latest lookup execution plans](https://app.buildbuddy.io/invocation/0c18083a-3519-4e85-8acb-f292e1207007) (submitted).

Reviewed the exact causal replay boundary. A borrowed replay key now
binds the cache key and canonical lowercase receipt digest, rejecting
malformed identifiers before authorization or database access.
Generated evidence IDs already used this digest format. Exact
receipt equality, root permission and live GOL provenance checks
still apply for well-formed replay requests.

- [Causal replay and provenance tests](https://app.buildbuddy.io/invocation/352c09f7-1cd9-4b34-a71e-5c68882f0a1d) (submitted).
- [Strict Gateway compilation and architecture](https://app.buildbuddy.io/invocation/aecd6124-c258-4cf8-b431-b08ae1bd0f6a) (submitted).

Reviewed the conversion of signed causal estimate columns to row
estimates. The conversion validates all column lengths before grouping
effect, timing and significance statistics. It also parses the counters
before allocating the estimates. The regression covers the 256-row
boundary and rejects unequal column lengths. Existing round-trip
coverage checks floating-point fidelity and nullable significance values.

- [Causal projection and provenance tests](https://app.buildbuddy.io/invocation/0ce7a722-29ee-42ed-b9ce-0e63129377d2) (submitted).
- [Strict Gateway compilation and architecture](https://app.buildbuddy.io/invocation/b9b8fc0a-c328-4bb1-9a73-174bd52a9157) (submitted).

Refined the causal plan protocol to prepare each actual statement and
measure it with EXPLAIN ANALYZE EXECUTE. The session explicitly forces
generic plans. This tests the optional predicate under plan reuse,
without relying on planner behavior for parameters on an EXPLAIN
utility statement. The prepared statements are released before the
fixture transaction closes.

- [Causal queries measured as prepared generic plans](https://app.buildbuddy.io/invocation/d0cb8fba-3bcd-4673-815a-3daa0b0ff5ce) (passed).

### Gateway local review checkpoint

Started a fresh BuildBuddy coverage collection after the federation,
mail, document indexing, replay, SQL ordering and GOL ownership batches.
The published checkpoint remains the comparable baseline until the new
report is attested. Its 153 production violations were concentrated in
Pengolo (31 in its main use case), GOL host (15), GOL service (9) and the
GraphQL schema (9). The 16 missing production entries were in the
document index adapter (3), Scribe adapter (3), workspace mail (2) and
workspace tools (8). The classification still excludes colocated tests
from production totals. Newly exercised paths need source-bound evidence
before any missing entry can be resolved.

- [Gateway coverage and CRAP checkpoint](https://app.buildbuddy.io/invocation/48c6d94d-609e-4595-a838-71b3731382d2) (submitted).
- [Gateway strict compilation and Clippy checkpoint](https://app.buildbuddy.io/invocation/1e6131de-3c62-492d-a26d-569240d62257) (failed: two indexing-slicing violations in the GOL test fixture).
- [Gateway Rustdoc checkpoint](https://app.buildbuddy.io/invocation/c0674f7d-c410-4a91-b9da-9aa14a67c771) (passed).

Replaced unchecked JSON assignment in the GOL budget test fixture with
checked lookups. Reviewed the Scribe private route test against the three
previously missing coverage entries: it already calls plugin ontology
listing, ChatGPT account operations and document inference directly.
The missing entries therefore still require instrumentation evidence.
Document inference now distinguishes send failures, upstream status
failure and malformed JSON through contextual errors. The transport
fixture covers the latter two failure classes.

- [Scribe private transport tests](https://app.buildbuddy.io/invocation/8eabfebf-5eba-41fa-8174-5a98e91cd8b4) (submitted).
- [Strict Gateway lint after GOL fixture correction](https://app.buildbuddy.io/invocation/115d527e-e354-4e47-98d2-59ef3a9965c9) (passed).

Reviewed bounded Scribe response collection. The byte limit already
covered advertised and streamed bodies. Incremental buffer growth now
caps requested capacity at the same limit, retaining geometric growth
without an oversized reserve near the boundary. The fixture checks
fragmented responses at the limit and one byte past it. Whole-process
peak memory still includes HTTP buffers and JSON decoding.

- [Scribe fragmented and bounded response tests](https://app.buildbuddy.io/invocation/b616b23d-aa13-4f78-a348-b727f2c9a2a8) (submitted).
- [Strict Gateway compilation and architecture](https://app.buildbuddy.io/invocation/825f603c-c612-400e-bf70-52a2190b7c89) (submitted).

Reviewed the legacy Scribe NDJSON generation stream. Complete frames
now deserialize directly from the transport chunk and only fragmented
frames populate the reusable assembly buffer. The frame limit applies
to the combined partial and incoming data. The regression exercises
oversize across chunks alongside the existing fragmented, truncated
and terminal-event cases. Throughput on a representative stream remains
unmeasured.

- [Scribe stream framing and transport tests](https://app.buildbuddy.io/invocation/abb38972-1471-482e-9b8c-5e7201395922) (submitted).
- [Strict Gateway compilation and architecture](https://app.buildbuddy.io/invocation/1627d309-9aff-4ae1-a75c-d31cf40e8ff9) (submitted).

Reviewed local generation wakeups against the durable replay scope.
A notification now identifies the tenant, generation and storage
lifecycle instead of carrying the generation ID alone. The subscriber
filters on all three values before replay, and the reconciliation
deadline has priority over queued unrelated notifications. The
regression checks mismatches on each axis and an exact wakeup.

- [Pengolo notification scope and strict Gateway build](https://app.buildbuddy.io/invocation/18588ca9-3611-4d3c-af63-ffe0d2104a1e) (submitted).

Reviewed audit history ordering against its tenant-qualified primary key
and the matching `idx_audit_events_tenant_occurred_at` index. The existing
descending timestamp and audit ID order is total within a tenant. The
PostgreSQL regression now inserts equal timestamps and checks both the
top result and the ordered pair under the same exact filter.

- [Audit ordering, immutability and tenant isolation](https://app.buildbuddy.io/invocation/64cc3b76-ed81-4970-ad70-8287cfb3f07b) (submitted).

The prepared causal plan comparison passed. The exact lookup switched
from the target index with incremental sort to the tenant/cache-key
primary key without a sort. Latest lookup retained the target index
and incremental sort. All four plans reported zero shared reads.

| Lookup | Shared hits before → after | Execution ms before → after |
| --- | ---: | ---: |
| Exact replay | 118 → 3 | 0.334 → 0.064 |
| Latest success | 3 → 3 | 0.133 → 0.091 |

These are single observations on the synthetic fixture and a forced
generic plan. Production latency still needs representative evidence.

Reviewed audit filters from GraphQL to PostgreSQL. Optional action,
resource type, resource ID and outcome retain exact equality without
normalization. A missing filter does not become an empty-string match.
Administrative authorization precedes the read, and result count is
bounded at the application and database entry points.

The Gateway coverage invocation completed. The downloaded receipt and
coverage digest match the CRAP report. Crapper still returned exit 1
on targeted evidence. Rust syntax and enclosing test attributes were
used to classify the report rows as production or colocated tests.

| Scope and revision | Measured rows <10 | 10–30 | >30 | Missing | N/A | Total |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Published checkpoint, production | 950 | 294 | 153 | 16 | 143 | 1,556 |
| Local checkpoint, production | 961 | 294 | 155 | 16 | 144 | 1,570 |
| Both checkpoints, colocated tests | 34 | 6 | 1 | 0 | 1 | 42 |

The two additional blocking production rows are the shared mail
`authorize_actor` (56) and MCP `authorize_mcp_delegation` (132).
They need direct tests for authorization outcomes. The largest existing
scores remain `authorize_effects` (14,042) and chat-tool `execute`
(11,556). The instrumentation gaps were unchanged at this checkpoint.
This report predates subsequent worktree edits.

- [Attested Gateway coverage and Crapper report](https://app.buildbuddy.io/invocation/48c6d94d-609e-4595-a838-71b3731382d2).

Reviewed paired audit event ownership. The operation retains one owned
event buffer and lends it to the store for each append. Terminal writes
reuse the payload instead of cloning scope, context and JSON details.
The append-only port still persists each observation independently and
telemetry reads from the persisted event fields. The regression checks
distinct event IDs and an unchanged operation ID for the two records.

- [Audit operation tests and strict Gateway build](https://app.buildbuddy.io/invocation/e6b134aa-23f3-4d07-bdbc-3510dbd61024) (submitted).

Reviewed persisted Pengolo delegation authority used by MCP token
authorization and workspace invocation. Both now share the same
generation read and deserialize the authorization context from the
borrowed snapshot. Current request time is applied once. The existing
identity, generation, scope and operation checks still run at their
respective entry points. Direct end-to-end coverage of the authorization
dispatch remains open.

- [Chat tool and MCP delegation tests](https://app.buildbuddy.io/invocation/dc1b8286-6aaa-453e-ac7b-2fea3c9d07a1) (submitted).
- [Strict Gateway compilation and architecture](https://app.buildbuddy.io/invocation/4ad23484-10c1-4645-885a-a10b8cf9722d) (submitted).

Reviewed release of MCP authorization responses after live permission
checks. Both conversation and Pengolo paths now use the same response
contract and reject a grant which expired during those checks. The
response takes its resource from the validated grant, keeps the
existing public fields and omits the parent capability. The regression
checks release before and at expiry.

- [MCP authorization response and delegation tests](https://app.buildbuddy.io/invocation/9437b642-29fd-4221-95ae-1b46170475f7) (submitted).
- [Strict Gateway compilation and architecture](https://app.buildbuddy.io/invocation/1abb1e58-f7b2-42cf-a372-96a82bc7d72b) (submitted).

Reviewed delegated workspace invocation after token resolution.
Conversation and Pengolo retain their own live authorization paths,
then share ToolRequest decoding and an expiry check immediately before
dispatch. The expiry calculation is the same one used for the MCP
authorization response. An invocation admitted before expiry may
complete under its existing cancellation and parent checks; the new
gate governs the start of dispatch.

- [MCP invocation and delegation tests](https://app.buildbuddy.io/invocation/b28769c6-7fc8-429f-88f1-d7caf11cba21) (submitted).
- [Strict Gateway compilation and architecture](https://app.buildbuddy.io/invocation/dbb1aedf-d5b7-49dc-9a74-43096861f29e) (submitted).

Reviewed expiry attenuation in the bounded MCP delegation registry.
Reuse requires the stored deadline to fit the new request. If several
otherwise identical grants fit, the registry selects the latest
eligible deadline. This preserves reuse for repeated tools while
preventing a shorter request from receiving a longer-lived token.
The regression issues a short grant after a long one and checks both
the returned expiry and later reuse of the long grant.

- [MCP lifetime regression and strict Gateway build](https://app.buildbuddy.io/invocation/c7fe1aa8-fc24-4fc9-b637-0b6a5d093270) (passed).

Revisited the private mail actor authorization path, which scored 56
at the local checkpoint. The handler borrows only the bridge, identity
service and authorization port needed for that decision. The rejection
contract is shared across key failure, inactive identity, permission
denial and backend failure. A direct regression covers those outcomes
and the successful path. The before/after score remains pending
source-bound coverage.

- [Mail callback decision regression and strict Gateway build](https://app.buildbuddy.io/invocation/4343a164-6229-4604-b5bd-2b095452db82) (submitted).

Extended the direct mail callback regression to exercise both actor
identifier size limits with a valid bridge credential. A separately
attested targeted coverage run covers the mail HTTP adapter tests only.
Its function evidence will be used to review the callback score, while
the component-wide checkpoint remains the comparable Gateway baseline.

- [Mail callback targeted coverage and CRAP](https://app.buildbuddy.io/invocation/8ad5d60c-7039-4b4c-b489-08f6f0a019e1) (passed, artifact digest and coverage receipt verified). Scoped results: `supplied_bridge_key` 3.00 and `authorize_actor` 7.00, both at 100% line coverage. This filter produced no hits for `authorize` or `ingest`; their scores require handler-level evidence..

Reviewed tenant settings and bounded connection listing in the SSO
adapter. Organization name, permission import and passkey policy now
come from one tenant-keyed row read instead of three statements, so
the fields share a snapshot. Missing settings keep the existing empty
name and disabled flags. Connection order is total because domain is
unique within the tenant. The PostgreSQL fixture checks default and
configured values. The two fewer requests follow from the code path;
latency has not been measured.

- [SSO settings and tenant isolation](https://app.buildbuddy.io/invocation/5eaef746-dfb5-4a08-b37d-84e332b21fdb) (submitted).

Extended the SSO inventory fixture beyond its 64-row cap. Connections
are inserted in reverse domain order. The test verifies the exact
ascending prefix, including the production-style enrollment row, and
checks the inventory from a different tenant remains empty.

- [SSO bounded inventory ordering and isolation](https://app.buildbuddy.io/invocation/196a6632-236b-467d-9399-2e4aec1526aa) (submitted).

Reviewed SSO connection protocol metadata across the database, domain
and GraphQL adapter. The domain now represents OIDC and SAML as an
enum. PostgreSQL decoding rejects unexpected protocol values and writes
the canonical names through the same type. GraphQL retains its existing
string values. The standalone policy test checks both wire values and
unknown-value rejection.

- [SSO protocol policy and strict Gateway consumers](https://app.buildbuddy.io/invocation/016decd3-0c5b-4b50-bdf7-cdf818ba4e27) (passed).

Reviewed selection of a connection protocol at the Polis and
PostgreSQL boundaries. Both ask the domain input for its single
protocol before I/O, so ambiguous inputs cannot be silently interpreted
as OIDC or SAML by an adapter. Polis compares the typed protocol of
the existing connection before reconfiguration. The policy test
covers selecting one protocol and rejecting both or neither.

- [SSO protocol and Polis credential reuse tests](https://app.buildbuddy.io/invocation/aad62af7-a2ae-4ea4-a777-809649ecd444) (submitted).
- [Strict Gateway compilation and architecture](https://app.buildbuddy.io/invocation/bfc6cbd0-b4eb-453b-a5c5-3026e4aa9fd0) (submitted).

Reviewed selection from the tenant-scoped Polis connection inventory.
Updates require a unique match for the persisted client ID and never
fall back to domain matching. Initial recovery may match a unique
canonical domain. Multiple matches now fail before credentials are
reused or a connection is modified. Tests cover ambiguous IDs and
domains, missing updates and absent initial connections.

- [Polis inventory selection and strict Gateway build](https://app.buildbuddy.io/invocation/44fcbb14-20a5-45d2-b424-54dbafa405c6) (submitted).

Reviewed the Polis reconfiguration response contract. PATCH forwards
only a nonempty string client ID and credential from the selected
record. The provider response must identify that same client before
Gateway accepts the result. POST continues to accept a newly assigned
nonempty client ID. Tests cover matching, changed, empty and incorrectly
typed response identifiers.

- [Polis reconfiguration identity and strict Gateway build](https://app.buildbuddy.io/invocation/129ba14d-d72d-42ee-b9be-a363fa68b8e0) (submitted).

Reviewed bounded error and response handling for Polis and discovery
HTTP reads. The existing 256 KiB body limit now also bounds requested
buffer capacity and rejects an oversized advertised length before
reading. Fragmented bodies still undergo incremental size checks.
The regression supplies uneven chunks exactly at the limit and one
byte beyond it.

- [Polis response budget tests and strict Gateway build](https://app.buildbuddy.io/invocation/1cc6f926-37ff-4b9c-8b0d-2c41b7cbc908) (submitted).

Reviewed the GraphQL administration error mapper, which scored 563.83
at the local checkpoint. The 24 public mappings now use an ordered
table of conditions, codes and messages. Classification preserves the
existing priority, compound conditions and generic fallback, and emits
only public text and the allowlisted code. The regression adds competing
causes, a domain ownership error across the cause chain and a
redacted inactive user error. Typed errors at individual backend
boundaries remain separate follow-up work.

- [Administration error mapping and strict Gateway build](https://app.buildbuddy.io/invocation/745e7575-0f39-4779-9acc-2bff822e7769) (submitted).

Reviewed identity failure classification across the user directory use
case and administration GraphQL adapter. Disabled and missing accounts
now return typed failures whose diagnostic text omits the user ID.
GraphQL recognizes the type through contextual errors and retains its
existing public unauthenticated response and mapping priority.

- [Typed identity failure and administration tests](https://app.buildbuddy.io/invocation/bffcfb89-0a3b-43c4-9672-d1917e2144e2) (submitted).

Reviewed the guarded user mutation contract in the IAM store port,
PostgreSQL adapter, application test double, and GraphQL error mapping.
Self-suspension and inactive-actor denials now cross these boundaries as
typed errors. The transaction still locks before rechecking the caller
and mutating tenant state. The GraphQL regression checks public recovery
codes and precedence through contextual errors. The PostgreSQL regression
checks the denial variants for self-suspension and cross-tenant access.

- [GraphQL recovery codes and strict Gateway build](https://app.buildbuddy.io/invocation/98193ac0-be63-48c6-854f-8edbdb44e572) (submitted).
- [PostgreSQL concurrent IAM mutation contract and Rustdoc](https://app.buildbuddy.io/invocation/e9272659-f5c3-4eca-9555-a8c5b958fcf1) (submitted).

Checked the order of the resumed passage scan in
`adapters/outbound/database/document_index.rs`. Its tenant, source and
revision predicates match the prefix of the retrieval-unit uniqueness
constraint on `(tenant_id, source_id, revision, ordinal)`. Sorting by
ordinal therefore defines a total order within the scan. The existing
PostgreSQL fixture already exercises enqueue, progress and checkpoint,
including stale leases. The component report still lists those three
functions as missing, so their coverage attribution remains open.

Reviewed the mail callback's ingestion command and pinned-revision
authorization branches in `adapters/inbound/utils.rs`. The bridge
validates live access before interpreting operation-specific fields.
A validated completion now borrows its upload destination and the
handler dispatches only valid stage or completion commands. All callback
paths share one authorization context constructor. Pinned authorization
checks the published revision before querying execute permission.
The regression covers malformed field combinations and upload limits.
Handler-level coverage of the external pipeline and upload interactions
remains open.

- [Mail callback regressions and strict Gateway build](https://app.buildbuddy.io/invocation/5261116b-e3ea-49d8-afb6-b0a02ea6ed39) (submitted).

Audited the bounded conversation reads against PostgreSQL uniqueness.
Message history breaks timestamp ties on the conversation-local message
ID. The conversation list breaks update-time ties on the tenant-local
conversation ID. Generation replay uses the exclusive sequence cursor
under the full key prefix (tenant, conversation, generation). The replay
SQL and bind order are unchanged, with query context added for errors.
The regression now requests two successive one-event pages and verifies
the terminal cursor returns an empty page.

The Pengolo file reservation scan intentionally has no ordering. A full
10,000-row batch triggers the quota error before any names are used.
Below the cap, the advisory-locked scan obtains the entire matching set
and name allocation uses an unordered set. AGE traversal still caps an
unordered path stream before edge deduplication. Reproducible membership
at that cap and the cost of ordering high-degree neighborhoods remain
open.

- [Conversation replay regression and strict Gateway build](https://app.buildbuddy.io/invocation/df6a939b-5e43-482b-abf1-6cd2b0db61ed) (submitted).

AGE now orders candidate paths by their ordered native vertex and edge
IDs before the SQL limit. The key distinguishes opposite traversals and
parallel relationships without sorting the property payloads. Tenant and
ontology predicates, traversal depth, and the final edge cap are
unchanged. The regression applies the cap to two competing routes and
collects paired PostgreSQL plans with and without ordering over the same
projection. The plan comparison isolates sorting cost on the fixture.
High-degree workload cost remains unmeasured.

- [AGE traversal, paired plans, and strict Gateway build](https://app.buildbuddy.io/invocation/a376c0a3-b161-4296-95ac-94621d6bb14a) (submitted).

Reviewing the consumers of the shared AGE SQL wrapper exposed a projection
mismatch in the preceding patch. The point lookup used for relation
endpoints must also return the new path key. Its tenant-scoped Cypher
projection now supplies the same ordered native IDs, and the PostgreSQL
fixture executes the production point query as well as the neighborhood
query. The invocation below supersedes the earlier AGE submission.

- [AGE point lookup, neighborhood plans, and strict Gateway build](https://app.buildbuddy.io/invocation/e7455cf8-fb70-455d-876b-27a28b547792) (submitted).

Reviewed the relation endpoint, name search, and neighborhood paths in
`application/usecases/explore.rs`. Neighborhood edge filtering now
borrows the IDs of already authorized nodes and events from the response
projection. This removes one ID copy per visible node and another per
visible event. Both endpoint permissions and visible event provenance
remain required, and non-administrative responses still omit private
properties. The existing regressions cover hidden events, edge
visibility and property redaction. The allocation reduction follows
from the ownership change; latency remains unmeasured.

- [Graph projection regressions and strict Gateway build](https://app.buildbuddy.io/invocation/b3194855-5cff-483d-86e4-84864d0f8d83) (submitted).

Explicit event and embedding searches now apply the same private worker
provenance redaction as global and structured searches. Authorization
still receives the original metadata, including the originating event.
The regression verifies that ordinary result fields remain visible while
private GOL fields are removed. Separately, the SSO enrollment fixture
now disables passkey MFA explicitly before checking the disabled session
behavior. Its earlier settings assertions had already enabled MFA, which
caused the sole failure in the prior 378-test Gateway run.

The AGE integration test passed within that prior run. The two-path
fixture recorded 87 shared buffer hits and no reads in both plans.
The ordered plan introduced an in-memory quicksort. Single measured
execution times were 7.807 ms without sorting and 4.476 ms with sorting,
which do not establish a speedup or a high-degree cost bound.

- [Prior Gateway run and successful AGE integration](https://app.buildbuddy.io/invocation/b437738b-5fa0-4a96-be08-ad60813f281d) (377 passed, SSO fixture failed).
- [Search regression and updated Gateway suite](https://app.buildbuddy.io/invocation/6f857a67-dfdc-47b2-b14f-cacda46655b0) (submitted).
- [Strict Gateway build](https://app.buildbuddy.io/invocation/cb808932-448f-4570-b9ec-8c904b6c622f) (submitted).
- [Gateway Rustdoc](https://app.buildbuddy.io/invocation/04383697-dc7d-41c7-8dbb-c4cb535247ab) (passed).

Reviewed tool-response completion in `application/usecases/chat_tools.rs`
and `application/usecases/workspace_tools.rs`. Both use the same compact
JSON byte-budget check. Counting serialization stops at the first
overflow and avoids materializing a second response buffer. The
existing chat, agent-state and Workspace limits and audit outcomes
are preserved. The direct regression checks exact limits, UTF-8 bytes
and escaped characters. Throughput and latency remain unmeasured.

- [Chat tools and MCP consumer tests](https://app.buildbuddy.io/invocation/ad5b76d6-c6bd-4ce7-998d-ab5163828269) (submitted).
- [Strict Gateway build](https://app.buildbuddy.io/invocation/9f8a0a22-1207-471f-aa60-016b117913df) (submitted).

Reviewed the eight ordinary Pengolo generation reads in the chat tool
dispatcher. They now reuse the capability's exact tenant, generation
and temporary-storage key through one lookup. Conversation memory
still rejects temporary capabilities before lookup, and delegated MCP
keeps its separate authorization flow. The web tool deserializes the
stored input by reference, removing a deep copy of the input JSON.
The dispatch match and its remaining CRAP blockers are still open.

- [Chat dispatch and MCP consumer tests](https://app.buildbuddy.io/invocation/7e4d553c-0732-4ac6-9313-14f07f65eaac) (submitted).
- [Strict Gateway build](https://app.buildbuddy.io/invocation/8a544001-c4e6-4bfa-ae3b-2d91a51f13af) (submitted).

Reviewed fallback scope resolution for the chat tool dispatcher.
Registry-backed scopes remain shared because they can serve concurrent
requests. A reconstructed Pengolo scope is owned by the request and
borrowed by dispatch, removing one reference-counted allocation from
the fallback path. The persisted capability lookup and live generation
authorization still precede construction of the scope. The audit and
subsequent tool checks receive the same resolved values.

- [Chat tool and MCP consumer tests](https://app.buildbuddy.io/invocation/0c3a40a3-b4cf-4b83-8425-dd643c41a977) (submitted).
- [Strict Gateway build](https://app.buildbuddy.io/invocation/0a88c005-3c17-4727-b6c7-ae5dd9685b47) (submitted).

Reviewed issue, resolution and lease release in the in-memory chat
capability registry. Issue rejects expired scopes before insertion and
uses one timestamp for validation, cleanup and reuse. Workspace reuse
also requires the same conversation, generation backend and storage
scope. Retaining a lease until expiry moves the token out of the lease
without copying its buffer. Regressions distinguish the added scope
fields and confirm that a rejected expired scope consumes no slot.

- [Capability registry and MCP consumer tests](https://app.buildbuddy.io/invocation/023c6001-6b53-4d48-a073-3333a0a91ebc) (submitted).
- [Strict Gateway build](https://app.buildbuddy.io/invocation/1e820985-7945-408d-962a-1cecda163db4) (submitted).

Reviewed the document compiler job dispatch within
`application/usecases/chat_tools.rs`. Status, cancellation, individual
save and batch save now live together behind the typed compiler
operation. The outer dispatcher retains live identity checks, audit
completion and response limits. The job handler retains its Pengolo
requirement and the existing per-operation call order. Individual
save still binds publication to the scoped generation before calling
the artifact service.

- [Compiler delegation and Gateway tests](https://app.buildbuddy.io/invocation/4a663a35-76be-45b4-a6fe-1b0b4f235358) (submitted).
- [Strict Gateway build](https://app.buildbuddy.io/invocation/32d3f60e-4b04-42c4-ad53-cdc28c00f094) (submitted).

## Monorepo integration stabilization

GitHub run 46919878880 for PR #194 at head `054081d2` passed the
multiarchitecture image validation and failed Build and test,
Engineering checks, and Coverage. Its BuildBuddy test invocation
reported 309 passing targets and seven failed targets. The required
GitHub check currently identifies Build and test. Engineering checks
also recorded Python formatting and strict typing diagnostics and a
Rust gate failure. These remain part of the stabilization scope.

The Vision outbox called an undefined append alias after successful
tuple decoding. The existing poison-pill handler consequently treated
valid entries as broken. The flusher now appends to the actual batch
list, retaining the existing isolation and invalid-entry behavior.
The tunnel Compose service now has its required opt-in profiles and
an explicit name, satisfying the release model and Utils contracts.
The three failing test targets plus the Vision coverage target are
being checked together.

Remaining workspace evidence includes strict Python and Rust,
workspace tests and E2E, the attested CRAP gate, and final CI on the
integration revision. General Gateway refactoring, high-degree AGE
benchmarks and documentation improvements are deferred to a separate
mission except where they address a blocking control.

- [Baseline GitHub CI](https://github.com/Aeluin-Technologies/Galadril/actions/runs/46919878880).
- [Baseline BuildBuddy tests](https://app.buildbuddy.io/invocation/e4bb5e0e-9871-4fde-a401-1c8a2b042bb8).
- [Vision and Compose blocking regressions](https://app.buildbuddy.io/invocation/a996e40b-006c-45c1-b435-2ae087533a53) (passed).

The baseline Python job reported 7,271 strict typing errors. Ruff
identified `third_party/hipporag/graph_reference.py`, which is outside
the gate's existing upstream-vendor exclusion. The reference file
has been formatted and a no-op path expression was removed from the
BGE-M3 loader to fix its unused-expression diagnostic. The workspace
Python gate is running again to separate the remaining lint and type
failures from formatting.

The baseline Rust build stops at the generated GOL wire binding.
Clippy reports ten missing safety contracts and eight unchecked
Option extractions. The binding's generation and verified consumer
contracts need a coordinated correction. The lint policy is unchanged.
The later focused Gateway strict build passed independently.

- [Baseline Engineering checks](https://github.com/Aeluin-Technologies/Galadril/actions/runs/46919878880).
- [Updated workspace Python gate](https://app.buildbuddy.io/invocation/7a353501-0cbc-43bd-89b3-d39ede5a3071) (submitted).
- [Focused Gateway strict build](https://app.buildbuddy.io/invocation/32d3f60e-4b04-42c4-ad53-cdc28c00f094) (passed).

The GOL wire binding now documents the reported unsafe operations.
Defaulted scalar fields explicitly use their schema defaults. Required
entry keys and digests return optional values at the generated boundary,
and the archive reader rejects absence as an invalid archive. The
FlatBuffers schema, verifier and checked public root are unchanged.
The regeneration instructions record that the hardening must be
reapplied when refreshing the checked-in binding.

- [GOL wire strict build and archive security tests](https://app.buildbuddy.io/invocation/e98dff2b-b76d-437a-a868-42625c8e38c2) (submitted).

The first GOL validation stopped at Rustfmt. The wire crate uses edition
2021, so it now uses that edition with the pinned formatter. Its
resubmission includes the strict build and archive tests.

The dashboard E2E failed before Chromium started: its container could
not type-check `browser-profile.ts` because `coverage-report.ts` was
missing from the Bazel runfiles and copied suite. Both lists now include
that module. Its package dependencies were already present in the
fixture lockfile. The other failing E2Es are included in the replay:
Pengolo failed while pulling pinned GHCR images (EOF), and pipeline
lifecycle timed out waiting for Vision's database and Kafka consumers.
Their causes remain distinct from the browser fixture.

- [First GOL check, stopped at Rustfmt](https://app.buildbuddy.io/invocation/e98dff2b-b76d-437a-a868-42625c8e38c2).
- [GOL check with pinned formatting](https://app.buildbuddy.io/invocation/f3b26c57-11ad-410e-9392-0944c0c76acf) (submitted).
- [Dashboard, Pengolo and pipeline E2E replay](https://app.buildbuddy.io/invocation/3722c04a-a9d7-4085-9f15-86fe0b7d40b1) (submitted).

The checked-in FlatBuffers binding has been restored to the generator
output. Its private module now expects only the two additional Clippy
diagnostics emitted by that output: undocumented unsafe blocks and
unchecked Option extraction. The existing wrapper, verified archive
readers, tests and global lint configuration keep their strict checks.
This supersedes the manual binding and reader edits above.

- [Generated binding, strict consumers, and archive security tests](https://app.buildbuddy.io/invocation/fa9dd36c-1f2b-42e6-bbb3-189f5a795edc) (submitted).

The authentication boundary tests now narrow YAML documents, mappings
and lists before evaluating the existing Kubernetes secret and mesh
policy assertions. No deployment configuration or policy was changed.
The baseline reported 12 strict typing diagnostics in this file. The
targeted regression is submitted; the updated workspace strict typing
result is still required.

- [Kubernetes authentication boundary tests](https://app.buildbuddy.io/invocation/b89892c3-c895-4dd3-8c31-66860821e160) (passed).

The focused Compose, Vision flusher, Vision coverage and Utils deployment
targets passed together. The Kubernetes authentication boundary tests also
passed. Neither result replaces the workspace coverage or strict typing
gate.

The database extension suite now handles both Docker exec output shapes
declared by the client and checks the PostgreSQL diagnostic report shape
before using its counters and wait events. The SQL, plan checks and
tenant isolation assertions are unchanged.

- [Database extension integration tests](https://app.buildbuddy.io/invocation/e728d7b2-3d1f-4f01-9099-91f289cfc91f) (passed).

The generated-module treatment passed the strict GOL build, and the
archive test passed. The same BuildBuddy submission exposed two
failures in the separate remote security suite: a previously
authorized title could not be read, and export after SpiceDB shutdown
did not produce the expected unavailable result. The tests now report
lease liveness and the exact outcome category without logging exported
data. Their assertions are unchanged. A replay uses the release profile
and disables test result reuse to confirm whether the failures
reproduce under presubmit conditions.

- [GOL strict build](https://app.buildbuddy.io/invocation/43d025e7-2ceb-42c2-856f-fff1f1e2bb30) (passed).
- [Archive and remote security results](https://app.buildbuddy.io/invocation/de9f8b94-2a4f-4460-8cb6-3c6011196a81) (archive passed; remote security failed two of six cases).
- [Remote GOL security release replay](https://app.buildbuddy.io/invocation/afdc7bad-904e-474d-b990-78094935723b) (submitted).

The remote export outage test expected the generic unavailable variant,
but the export contract distinguishes an unavailable relationship
authority from an unavailable archive. The test now requires
`AuthorizationUnavailable` after SpiceDB stops. Export behavior and the
fail-closed assertion are unchanged. The remote title read remains
under investigation independently.

- [Release replay with the precise export outage assertion](https://app.buildbuddy.io/invocation/f8d12313-9c90-4d6b-8cf4-bf82eafb9ad9) (passed).

Baseline strict Python diagnostics cluster around dynamic values and
third-party boundaries. The categorized sample includes 1,809
`reportAny` findings and 344 `reportUnknownVariableType` findings.
The Amarth router returned an untyped result dictionary despite
having a fixed structure. Its public result now defines the existing
fields and effect type, and Vision consumes that contract directly
without a local cast. Return values and analysis algorithms are
unchanged. Third-party graph and dataframe typing remains open.

- [Amarth and Vision causal contract tests](https://app.buildbuddy.io/invocation/01f20ab4-b1dc-4495-9fab-3559c5925569) (passed).

The completed workspace Python run confirmed that all 541 files were
formatted. It still reported 29 Ruff findings and 7,269 strict typing
errors, including 374 in Vision. All 29 Ruff findings were in the
HippoRAG test reference and Vision's vector test. The changes preserve
zip truncation and restore the missing query-to-passage fallback using
the same instruction as the pinned upstream code. Local Ruff fixed
the remaining safe lint issues. The workspace gate is running again
with the locked tools. Strict typing of the reference remains open.

- [Workspace Python report after formatting](https://app.buildbuddy.io/invocation/7a353501-0cbc-43bd-89b3-d39ede5a3071) (format passed, lint and typing failed).
- [HippoRAG reference and Vision vector tests](https://app.buildbuddy.io/invocation/56b741a4-fb6a-4ed3-b79c-46015ef82f05) (submitted).
- [Workspace Python gate after lint corrections](https://app.buildbuddy.io/invocation/56d51884-42f5-497a-a5f4-b0b7bb173535) (submitted).

The Amarth router and Vision causal runner tests passed. The dashboard
replay found that the newly declared coverage fixture was private to
the front package. It now has the same E2E-only Bazel visibility as
the two existing browser fixtures. The focused Dashboard replay
supersedes the browser portion of the earlier combined run.

- [Dashboard E2E after the visibility fix](https://app.buildbuddy.io/invocation/4049203a-69c1-4431-809c-4dd673087729) (passed).
- [Workspace Rustfmt, Clippy and Rustc](https://app.buildbuddy.io/invocation/0337d678-e84b-4dfa-b5e8-a132af949620) (passed).
- [Workspace Rustdoc](https://app.buildbuddy.io/invocation/f4cbcebb-0019-4bb3-b76c-77dae158c764) (passed).
- [Workspace architecture and suppression checks](https://app.buildbuddy.io/invocation/45b20bd5-f718-43ec-bc8e-c0ef89436a12) (passed).

The workspace architecture and suppression checks passed. The release
replay also passed the full remote GOL security target with the precise
outage assertion. The earlier unoptimized title read failure did not
reproduce in the CI profile. Neither result verifies all required
checks on the final integration revision.

The full coverage and CRAP workflow has been submitted using the
repository collector, unchanged target query and existing threshold.
It runs both gates and retains the available report artifacts even
when a gate returns a failing status.

- [Remote GOL security release replay, Bazel child](https://app.buildbuddy.io/invocation/347a1169-eee7-49cb-96db-3b253ae373ad) (passed).
- [Workspace coverage and CRAP gates](https://app.buildbuddy.io/invocation/011b94ce-c7ab-4e1f-b43b-2857eeae51bc) (submitted).

The second workspace Python report confirms Ruff formatting and lint
both passed. BasedPyright still reports 7,237 errors on that snapshot.
One confirmed defect was a potentially unbound response after the SSO
private-request retry loop. The fixture now tracks the last output and
uses one decoder for both Docker exec output shapes. GraphQL and
SpiceDB responses are narrowed before inspecting their fields. The
retry limit and security assertions are unchanged.

- [Workspace Python report with Ruff passing](https://app.buildbuddy.io/invocation/56d51884-42f5-497a-a5f4-b0b7bb173535) (typing failed).
- [SSO release integration tests](https://app.buildbuddy.io/invocation/71e2b186-d3f2-4917-96f7-3b0be59dad56) (passed).

The workspace-wide Rustfmt, Clippy, Rustc and Rustdoc checks passed
on the recorded worktree snapshot. The full presubmit test command
and negative Rust gate fixtures are now running. The Dashboard and
Pengolo child logs showed active remote test actions. No terminal
result from those scenarios is recorded yet.

- [Full Bazel presubmit tests](https://app.buildbuddy.io/invocation/96b84dda-b377-4729-aef2-d14b91689cbe) (submitted).
- [Intentional Rust gate failure fixtures](https://app.buildbuddy.io/invocation/91bbe55e-44d6-4484-906d-b573e587cc60) (passed).

The database extension integration target, release SSO integration,
and negative Rust gate fixtures passed. Amarth's four logging modules
now use the typed structlog standard-library factory already used in
Vision. This addresses the repeated unknown logger and method types
without changing event names or bound fields. Strict typing of the
other Amarth library boundaries remains open.

The database multiarchitecture image test was submitted using the
release and ci-push configurations used by GitHub. This is the image
validation test, with no image publication command.

- [Amarth tests](https://app.buildbuddy.io/invocation/2519b3eb-eea7-4aa9-9a6b-0f15952fb8db) (passed).
- [Multiarchitecture image validation](https://app.buildbuddy.io/invocation/3821b5d4-5ee9-40fb-a2b6-679a6461ae48) (passed).

The coverage test found that lint edits to the HippoRAG reference
changed its pinned AST fingerprints. The reference now retains only
formatting changes, and every method and function fingerprint matches
the original provenance manifest. The test and manifest are unchanged.
The reference-specific Ruff and strict typing diagnostics are open
again. The previous all-green Ruff result applied to the superseded
snapshot.

The coverage run also recorded a Nuxt consumer failure resolving
trace-mapping through a staged pnpm dependency. The coverage replay
tests whether the standard Bazel filesystem patch was interfering
with the staging links by using the same native resolver mode as the
neighboring frontend checks. No test or coverage target was removed.

- [Nuxt coverage and upstream reference replay](https://app.buildbuddy.io/invocation/52088070-2d6e-4c9b-adbc-03bda4a3bc1f) (submitted).

Disabling the Bazel Node filesystem patch did not resolve the Nuxt
coverage failure and has been reverted. The next BuildBuddy probe
compares the trace-mapping link and package manifest in the pnpm
output tree and test runfiles. The HippoRAG provenance test is now
running independently of Nuxt so a frontend failure cannot prevent
its execution.

- [Nuxt coverage reproduction](https://app.buildbuddy.io/invocation/52088070-2d6e-4c9b-adbc-03bda4a3bc1f) (same module-resolution failure).
- [Nuxt dependency tree probe](https://app.buildbuddy.io/invocation/a1fd69db-ac43-4bf2-b723-cf28acd73013) (submitted).
- [HippoRAG provenance and retrieval replay](https://app.buildbuddy.io/invocation/f9eeedae-e325-41de-8b26-0ad13055eb18) (passed).

The separate HippoRAG provenance and retrieval replay passed. The first
Nuxt probe built the target but stopped when `bazel info` tried to resolve
the injected runner toolchain outside the build invocation. The updated
probe uses the build-created `bazel-bin` link. A second run reproduces
the production test under coverage with all Bazel outputs downloaded.
This tests whether the minimal download policy leaves native Node
resolution with incomplete dependency directories. No persistent
Bazel setting was changed for the probe.

- [Nuxt runfiles inspection](https://app.buildbuddy.io/invocation/0fee42e3-e655-46ab-ad74-883f72d39092) (passed).
- [Nuxt coverage with complete output download](https://app.buildbuddy.io/invocation/c8aa9f48-60f5-4f58-aa94-bb4c253c3fe2) (passed).

The Nuxt production coverage test passed when BuildBuddy downloaded all
outputs. Coverage CI now requests materialization of frontend
`node_modules` outputs while retaining minimal remote downloads for
the rest of the workspace. The focused replay uses the same
instrumentation filter and test instrumentation as the full collector
to check whether that narrower policy suffices.

- [Nuxt coverage with complete output download, Bazel child](https://app.buildbuddy.io/invocation/3d7afe15-0df8-46a0-9c13-30a7bf884b6f) (passed).
- [Nuxt coverage with frontend-only output download](https://app.buildbuddy.io/invocation/7e4f4eab-5d44-4035-821c-ad98cb629803) (passed).

The Utils mail-store authorization boundary now validates stored grants
as arrays of known rights before resolving access. Invalid stored
values fail closed; valid grants retain the existing implicit view
rule. The regression places a malformed grant in SQLite and verifies
that it cannot authorize an operation. The transaction context manager
also now declares a generator return type as required by the Python
toolchain. The rest of the SQLite row typing remains open.

- [Utils authorization, workflows and history](https://app.buildbuddy.io/invocation/b07b276a-3685-42cc-8d40-bc5d4e4476f2) (passed).

The Dashboard E2E, the Nuxt coverage target with targeted downloads,
and the Utils security, workflow and history tests passed. The first
global coverage run returned test exit 3 and CRAP exit 1. Its receipt,
CRAP JSON and LCOV digests were verified. The report contains 8,349
function rows, with 523 scores above 30 and 542 missing measurements.
These are raw workspace counts, including tests and coverage gaps from
failing targets. They do not establish the number of production
violations on a successful collection. The global gates were resubmitted
after the independently verified Nuxt and HippoRAG corrections.

- [First global coverage and CRAP evidence](https://app.buildbuddy.io/invocation/011b94ce-c7ab-4e1f-b43b-2857eeae51bc) (both gates failed).
- [Updated global coverage and CRAP](https://app.buildbuddy.io/invocation/d91d5db4-b324-4181-aeaf-27ebfb80ce2e) (submitted).

The failed workspace coverage receipt flags 73 missing rows under the
document compiler service. Of these, 45 are in the application, worker
and gRPC files. The global query excludes the Docker-tagged transport
suite, while the included queue tests compile a narrower module set.
A targeted compiler coverage run now measures the transport,
supervisor and worker-engine targets together to determine which gaps
these existing tests can cover. The global coverage query remains
unchanged. Vision's outbox also shows that a scoped score can differ
from a failed workspace snapshot, so the earlier outbox score is
retained as scoped evidence only.

- [Compiler transport and worker coverage probe](https://app.buildbuddy.io/invocation/854ac3db-1b69-4ef4-b0ea-9ab6b13d6ffa) (submitted).

The baseline scored Vision's modality inference at CRAP 48. A single
extension-to-modality table now replaces the repeated suffix tests.
The metadata, raw payload and suffix precedence is preserved, including
fallbacks for absent and blank inputs. The tests now pin those precedence
cases explicitly. The first submission named a nonexistent adapter
target and was superseded by a run with the actual routing target.

- [Vision modality helpers, tasks and routing coverage](https://app.buildbuddy.io/invocation/c164cfb8-70b3-4b1d-ae43-d6b18768e28c) (passed).

The second global collection reported 18 failing frontend tests.
Their coverage merger attempted to import `front/testing/node-profile.ts`
without that file in the test runfiles. The rules_js patch now includes
the adapter target's direct files as well as its dependency runfiles.
No fallback or evidence check was removed. The replay covers three of
the failing frontend targets under the workspace instrumentation mode.

The targeted compiler transport and worker collection completed and its
LCOV, report and receipt digests were verified. It measured 147 compiler
rows, with 34 missing and 10 above 30, versus 73 missing in the earlier
global snapshot. These scopes differ. The result supports including
transport evidence in a future global collection, while leaving
individual missing paths and blocking scores to resolve.

- [Frontend coverage runfiles replay](https://app.buildbuddy.io/invocation/96648537-066c-4c7e-8514-9a478e16b2c1) (passed).

All three regressions for the Node coverage merger passed, as did
the database multiarchitecture image validation. The attested Vision
probe scored `infer_raw_modality` at 12.19 with 78.57% coverage, down
from 48 on the earlier workspace snapshot. These scopes differ.
The targeted result is below the blocking threshold and above the
stretch target.

The combined E2E replay reached the remote runner's 30-minute cap
while the pipeline lifecycle test was active. That timeout does not
establish a pipeline assertion failure. The longer full presubmit
remains active. The global coverage and CRAP gates were resubmitted
after the independently verified Node runfiles fix.

- [Global coverage and CRAP after the Node runfiles fix](https://app.buildbuddy.io/invocation/e363ce68-01fa-47ca-8532-984de94d3890) (submitted).

Inference model, storage, and plugin loggers now use the typed structlog
factory already verified in Amarth. This removes a shared source of
unknown method types without changing event names, payloads, or logging
configuration. The consumer tests and workspace strict type report
have been resubmitted. The previous presubmit still includes the
superseded HippoRAG snapshot and is tracked separately.

- [Inference and plugin logger consumers](https://app.buildbuddy.io/invocation/c96c68ab-9539-46f1-a3d0-235634b2e88e) (passed).
- [Updated workspace Python diagnostics](https://app.buildbuddy.io/invocation/e308895e-0ce2-4166-8023-360c54b7c58e) (submitted).

The inference and plugin logger consumer tests passed. Seven additional
Scribe, sandbox controller and Ontology runtime modules now use the
same typed factory. The changes preserve the existing emitted event
names and fields. Their runtime, sandbox, extensions, routing and
ontology tests are running separately.

- [Scribe and Ontology logger consumers](https://app.buildbuddy.io/invocation/23de9c6e-8478-4e0c-acf9-2ca37b26c2c0) (passed).

The document compiler transport target is now included in the global
coverage query alongside the existing Gateway integration target.
The attested compiler probe measured application, gRPC and object-store
paths that had missing records in the global snapshot. The query
retains every previously selected target and preserves its thresholds.
The active global run predates this query change. Its results will
remain useful as a comparison but cannot validate the expanded query.

- [Expanded coverage target selection](https://app.buildbuddy.io/invocation/472891e2-36df-4cd9-b5e6-9af3c9187edb) (passed).

The Scribe and Ontology consumer tests passed. The coverage target
query passed and selects both Gateway and document compiler transport.
The latest workspace Python report recorded 7,119 typing errors, 28
Ruff lint findings on the preserved HippoRAG reference and one
formatting finding. The formatting finding in the Utils pipeline was
corrected. Eru now uses the same typed logger factory as the other
verified components, preserving its logging calls and runtime
configuration. The Eru tests and its inference consumer are running.

- [Workspace Python diagnostic snapshot](https://app.buildbuddy.io/invocation/e308895e-0ce2-4166-8023-360c54b7c58e) (failed).
- [Eru, inference consumer and Utils pipeline tests](https://app.buildbuddy.io/invocation/bf92030f-a462-465f-a95c-0af8ffa79412) (passed).

The pinned HippoRAG reference now binds its missing
`get_query_instruction` dependency at module scope using the exact
query-to-passage entry from the vendored upstream prompts. All function
and method AST fingerprints still match the original provenance
manifest. This corrects the undefined-name diagnostic without changing
the pinned methods. The remaining vendor lint and typing diagnostics
are still open.

- [HippoRAG provenance and retrieval after prompt binding](https://app.buildbuddy.io/invocation/4b190860-2ec4-4dd7-9f4f-47f7f612e34b) (passed).

The Eru and HippoRAG test lots passed. The Python quality target now
includes the official pandas 3.1 type stubs in the engineering group
only. The lockfile adds pandas-stubs 3.1.0.261029 and preserves all
other locked versions. The dependency is scoped to the analyzer
target and does not change application imports. The strict replay
will verify Bazel lockfile compatibility and reveal which dataframe
diagnostics remain with the public pandas types available.

- [Workspace Python gate with pandas stubs](https://app.buildbuddy.io/invocation/1ceabd31-aa55-4fe0-a77d-3667e60bbf9f) (submitted).

### Automated Python typing batches

The strict Bazel Python command now exports BasedPyright JSON and its source
manifest. `typing_batch` audits snapshots, normalizes portable annotations,
checks candidate patches with Ruff and uses Git to apply all accepted hunks
together. It reports inferred and observed candidates separately from
contracts established by the original implementation. Existing annotations
remain intact. Observed runtime types produce an audit only.

The first matched BuildBuddy snapshots each analyzed 540 files. The LibCST
logger migration changed nine files across Eru, Scribe and Amarth. Pyrefly
inferred three string parameters for Whisper's local download function.
Together these changes reduced strict diagnostics from 6,477 to 6,445.
The comparison found 22 fewer `reportAny`, three fewer
`reportMissingParameterType`, four fewer `reportUnknownArgumentType`, three
fewer `reportUnknownParameterType` and no introduced diagnostic signature.
All 540 files passed Ruff. Eighteen targeted Bazel targets passed, including
HippoRAG provenance and retrieval, with the lockfile in `error` mode.

- [Strict JSON before the pilot](https://app.buildbuddy.io/invocation/9e7ee3c6-6cb9-4f58-85c4-c803b0fb12a1)
- [Strict JSON after the pilot](https://app.buildbuddy.io/invocation/4f589d03-7958-4f01-bcc0-331d02210903)
- [Ruff and strict Python gate after the pilot](https://app.buildbuddy.io/invocation/95c46877-d92a-43e5-9bc8-6a800ef2c557)
- [Targeted test suite, architecture and scoped Gazelle](https://app.buildbuddy.io/invocation/43da92ae-def2-4a6f-aa45-426cc8fed0a9)

The next sweep passed 532 proprietary implementation and test files and eight
first-party typing files to Pyrefly in a disposable copy. It generated
14 annotations. The audit parked eleven returns without a qualifying strict
finding and three parameters needing a semantic contract. A deterministic
rule independently identified nine ignored parameters in local callbacks in
`machine-learning/eru/tests/llm/test_outlines_base.py` and
`plugins/tests/test_utils_api.py`. `object` preserves the range of accepted
values for arguments the callback never reads. The patch was applied, and the Eru, Utils, HippoRAG and typing tool tests
passed on BuildBuddy. The resulting 542-file strict report dropped from
6,445 to 6,427 errors. The comparison found nine fewer
`reportMissingParameterType` and nine fewer `reportUnknownParameterType`
without any newly introduced signature. Ruff passed on all 542 files.

- [Source manifest and inference-policy tests](https://app.buildbuddy.io/invocation/a97ce8f7-0313-4a54-80f6-d13041e922b0)
- [Contract batch and architecture](https://app.buildbuddy.io/invocation/e6872bbe-e0a3-4206-ad76-b8379a1fea87)
- [Strict JSON after the contract batch](https://app.buildbuddy.io/invocation/711a6b53-aced-4ed3-a5d9-624bcc4d2ca2)
- [Ruff and Python gate after the contract batch](https://app.buildbuddy.io/invocation/a4a68827-1ab4-4827-9149-083e8e16f1a9)

HippoRAG 2.0.0a5 is vendored at `d5c8329422e0a0b834a15874545cb6a74b4f9b26`.
All 63 shipped upstream file hashes match the manifest, including three
documented downstream patches. The graph reference matches its original
checkout and the provenance and replay tests pass. Ruff and direct Python
analysis exclude this vendor directory. First-party consumers and their
external API contracts remain checked.

The workspace Python gate is still red. Most remaining findings involve
external dependency types, dynamic data and mismatched contracts. Static
annotation inference has very low yield for those families. The separate
[workspace Bazel run](https://app.buildbuddy.io/invocation/7e0cb1fa-8526-4654-aad6-e3aa79dc51f0)
reported that the Kubernetes ambient test could not reach a Docker daemon
on its runner.

### BasedPyright diagnostic clusters

The 6,427-error baseline contained 1,963 production diagnostics, 4,129 test
findings, and 335 tooling or example findings. Production was dominated by
`reportAny` (852), `reportUnknownMemberType` (290) and
`reportUnknownVariableType` (207). The most affected files were Grounded SAM
(187), Prithvi and the Amarth router (137 each), and the Utils store (114).
Test diagnostics were dominated by `reportAny` (1,205), `reportArgumentType`
(855) and `reportUnknownMemberType` (401). The largest test clusters were
Utils history (285), SSO (251), the Envoy contract tests (189), and the
plugin deployment and MCP workspace tests (176 each). The audit also grouped
reports by file, rule and first-line message to identify common causes.

The first LibCST lot wrapped 47 literal secret parameters in Scribe and
Utils OAuth fixtures. It also replaced 21 deprecated `AsyncIterator`
annotations on `@asynccontextmanager` generators with `AsyncGenerator`,
including 15 production annotations. No fixture validation or async
lifecycle behavior changed. BasedPyright recorded 6,359 errors, 68 fewer
than the baseline with zero introduced diagnostic signatures. The targeted
BuildBuddy tests and architecture check passed.

- [After the secret and context-manager batch](https://app.buildbuddy.io/invocation/f76e7601-e42a-4e9d-85b5-e10991b6594c)
- [Secret and context-manager consumer tests](https://app.buildbuddy.io/invocation/9d7f26df-09f1-4ade-bfac-73c027ff544b)

The JSON diagnostics included 111 receiver ranges with repeated errors on
scalar members of Pydantic's `JsonValue`. LibCST used those ranges to rewrite
64 literal test paths in nine plugin files. The shared `json_at` test helper
checks objects and arrays at each step and preserves the asserted values.
The initial patch resolved 694 findings and surfaced 18 new diagnostics
where a consumer required a scalar or container instead of a generic JSON
value. The final patch checks those expected types at their point of use.
The JSON batch resolved 735 findings with no introduced signature. All nine
original plugin targets and scoped Gazelle passed. The consolidated replay
ran 12 test targets and the architecture check successfully.

- [Plugin JSON test batch and scoped Gazelle](https://app.buildbuddy.io/invocation/9ccec6fd-78f9-4278-942d-34185a85f518)
- [Final plugin, quality, provenance and architecture replay](https://app.buildbuddy.io/invocation/b1940b3c-92d8-4c60-82fc-2012b0bde1a4)

The SSO and authentication fixtures validate the Docker port binding at the
point where it enters the test. The SSO origin is assembled from a verified
string, preventing an unknown SDK type from propagating into request helpers.
This resolved 138 findings across the SSO, authentication and dashboard tests.
Both targeted authentication suites passed in the release configuration.

- [SSO and authentication release integration tests](https://app.buildbuddy.io/invocation/58e5554b-b943-49d0-99db-efa34ebff504)

The final strict report analyzed 543 files and recorded 5,486 errors.
Production went from 1,963 to 1,948 and tests from 4,129 to 3,203. Tooling
and examples remained at 335. The final comparison by file, rule and
message found 941 removed diagnostic signatures and zero introduced ones.
Ruff format and lint passed on all 543 files. Bazel used `--lockfile_mode=error`
for the reports and tests. The strict Python lane remains red.

- [Final structured BasedPyright report](https://app.buildbuddy.io/invocation/88040fb5-2720-4998-8978-a390de66dd7a)
- [Final Ruff and Python gate](https://app.buildbuddy.io/invocation/3a67f379-deef-4aa5-a2d5-def333e9a84c)

### Inference schema and loader contracts

The inference model interface now returns `ModelSchema` for input and output
schemas. LibCST aligned the concrete models, offline test doubles and E2E
fixture with that contract. Literal schemas retained their existing values.
The three Pydantic-generated schemas validate against the same recursive
JSON type before publication. Six example artifact loaders now accept the
`model_name` keyword defined by `ArtifactLoader`.

The contract test failed on the missing validator before the implementation.
The strict report on the corrected snapshot analyzed 543 files and moved
from 5,486 to 5,452 errors. The comparison by file, rule and message found
22 fewer `reportExplicitAny`, 12 fewer `reportIncompatibleMethodOverride`,
and zero introduced signatures. Ruff format and lint passed on all 543 files.

- [Behavioral test before implementation](https://app.buildbuddy.io/invocation/5d7661ab-8cda-477f-b532-60eb14c52c61)
- [Strict JSON for the inference contract batch](https://app.buildbuddy.io/invocation/5e9b7f41-4b1f-428e-bd11-75431f0b7ac0)
- [Ruff and Python gate for the inference contract batch](https://app.buildbuddy.io/invocation/96faaaa0-4ed5-4a85-80ac-ebef95cb8f71)

The engine suite passed all 14 cases in the BuildBuddy runner's Linux sandbox.
Architecture, scoped Gazelle and the Ambient scheduling analysis test passed
independently. The Ambient integration target remains host-scheduled because
it requires Docker and kernel facilities unavailable on the shared runner.

- [Engine suite in the BuildBuddy runner sandbox](https://app.buildbuddy.io/invocation/f08c0d7b-a01e-4dd5-a4dd-3107e7cb4797)
- [Architecture, Gazelle and Ambient scheduling](https://app.buildbuddy.io/invocation/19b4a3fe-e1bb-4e0a-bc5a-cd75b078b226)

The nine inference targets also passed in the BuildBuddy runner's Linux
sandbox with `--lockfile_mode=error`. The ordinary RBE replay was still
pending at this checkpoint.

- [Nine inference targets in the BuildBuddy runner sandbox](https://app.buildbuddy.io/invocation/42bc58a6-a6a9-4e49-a101-ad0dc7ba43f1)
- [Ordinary RBE replay](https://app.buildbuddy.io/invocation/0ac320df-fad5-4cb8-adaa-4b6d906db71d)

### Temporary CI typing exception

The Python CI lane runs BasedPyright with the existing strict configuration
and emits the complete JSON report. Rule-based findings from a completed
analysis are advisory during integration. Analyzer execution or configuration
failures, incomplete reports, and Ruff findings still fail the lane. The
`python` and `python-diagnostics` commands retain their strict exit status.
Return the workflow to `python` once strict typing is ready to gate integration.

Before the exception, the combined ONNX, Envoy, Amarth and MCP snapshot
reduced strict findings from 5,452 to 4,757 across 543 files. All 16 targeted
test targets passed and Ruff lint and formatting passed. The report contained
701 removed and six new diagnostic signatures. Follow-up fixes were submitted
with the SSO, plugin and GOL batches.

The advisory lane passed with Ruff green across 543 files and retained all
4,358 strict diagnostics in `python-quality.txt`. The follow-up ran 22 test
targets and the architecture check successfully. Scoped Gazelle, 85 Rust
engineering targets and the database image layout test also passed with
`--lockfile_mode=error`. The full presubmit reported a failure in the Ambient
integration test because its BuildBuddy runner could not reach a Docker daemon
to start k3d.

- [Strict JSON comparison](https://app.buildbuddy.io/invocation/405fa18d-6df7-4539-821d-09887da59b76)
- [Targeted test results](https://app.buildbuddy.io/invocation/c9584f0f-80ca-4b60-be81-2af4133c343e)
- [Follow-up strict report](https://app.buildbuddy.io/invocation/c4b2cb91-1b36-43ef-89ae-8e974d651c67)
- [Follow-up tests and architecture check](https://app.buildbuddy.io/invocation/526329bd-2673-4bf7-ae67-847c7712ab69)
- [Advisory lane and regression tests](https://app.buildbuddy.io/invocation/56b95bef-d5ba-4219-acf5-a917980a292a)
- [Workspace Rust engineering checks](https://app.buildbuddy.io/invocation/db9d61de-59a2-4a28-919d-8c250f21f367)
- [Database image layout test](https://app.buildbuddy.io/invocation/7e01139c-ed89-4beb-b62f-a53638f2dafb)
- [Scoped Gazelle verification](https://app.buildbuddy.io/invocation/996512ae-1f4e-4806-bbf8-0e3f7413bf8d)
- [Full presubmit and Ambient failure](https://app.buildbuddy.io/invocation/8c891ccf-6738-4c61-8b22-43697bc05a82)

### Temporary CI CRAP and coverage exceptions

The Coverage workflow reports CRAP scores above 30 and unmeasured functions
as warnings and retains them in the full report. Invalid evidence and
unsuccessful Bazel coverage still fail the workflow. The strict `crap` command
continues to block both findings. Return the workflow to it after remediation.

The workspace LCOV capture completed successfully and reported 512 scores
above 30 and 379 unmeasured applicable functions. Focused testing of the gate
CLI improved `main` from CRAP 289.0045 at 2% coverage to 18.1837 at 84%.
The advisory replay passed all 295 coverage test targets. It reported 511
scores above 30 as warnings and still failed on 379 unmeasured functions.

- [Workspace coverage and strict CRAP report](https://app.buildbuddy.io/invocation/e4425f7e-6cf5-4784-aa78-5403bd60e471)
- [Focused quality CLI coverage](https://app.buildbuddy.io/invocation/7e1dcc7b-0794-44e5-8516-de306efa7f0c)
- [Advisory-mode regression tests](https://app.buildbuddy.io/invocation/0250c22f-a9af-46ad-857b-cdfcf50bfb34)
- [Workspace coverage with advisory scores](https://app.buildbuddy.io/invocation/2d0920eb-5168-4665-b343-d3094bab5f0b)

### Ambient execution on BuildBuddy

The current shared Firecracker pool booted Linux 6.18.57 with working keyring
sysctls and Docker 24.0.9. The initial Ambient run created its k3s cluster
and reached the Istio installation. Kubernetes reported insufficient memory
for Istiod with the ordinary Docker test profile. Ambient now requests the
shared Docker E2E profile, which reserves six Compute Units for the cluster
and application workloads. The scheduling test checks the remote Docker
configuration.

With the E2E profile, Istiod became ready. The `install-cni` container then
entered `CrashLoopBackOff`, and Helm timed out waiting for the Istio CNI
DaemonSet. The runner now includes the previous CNI container logs in its
bounded failure diagnostics.

Native nftables created the host address sets on Firecracker. Istio 1.31.1
then failed to identify the kubelet process because k3s embeds it in the `k3s`
binary. The Ambient test now pins all four charts to Istio 1.32.1, which
includes the k3s process detection fix. The chart hashes match the published
Istio index.

With Istio 1.32.1, the CNI became ready and ztunnel reached its readiness
listener. The BuildBuddy k3d guest rejected IPv6 sockets. The k3d test values
now select IPv4 for both the CNI and ztunnel. BuildBuddy passed all five
Ambient security scenarios and the scheduling test with `--lockfile_mode=error`.

- [Docker and kernel capability probe](https://app.buildbuddy.io/invocation/2d40f8f2-94c4-4ad8-a78c-4fc4dc12783c)
- [First Ambient run on Firecracker](https://app.buildbuddy.io/invocation/d33aedda-ea10-42e6-a83a-47ace5a1cc44)
- [Ambient run with the shared E2E profile](https://app.buildbuddy.io/invocation/602b107c-cc8e-4918-9f25-be30b624618a)
- [Ambient nftables run with Istio 1.31.1](https://app.buildbuddy.io/invocation/e15dc082-aeae-4f45-9624-459fb0448b81)
- [Istio k3s process detection change](https://github.com/istio/istio/commit/dc80b397c589de0ede802cd29b155e51758a893f)
- [Ambient run with Istio 1.32.1](https://app.buildbuddy.io/invocation/56323b69-0541-468f-8eb9-9736a7aace59)
- [Ambient scheduling with Istio 1.32.1](https://app.buildbuddy.io/invocation/c1ec9a37-3876-4299-837d-87a59e386594)
- [Ambient integration scenarios with IPv4](https://app.buildbuddy.io/invocation/69b349be-dac0-4cd7-81eb-128e6ece5a1e)
- [Ambient scheduling with IPv4](https://app.buildbuddy.io/invocation/811cae90-18ba-4956-99aa-015ef8aff34c)
- [Coverage pilot for database, Envoy and SpiceDB contracts](https://app.buildbuddy.io/invocation/970f97cd-edc2-4e4c-bcab-c1d8cf5eca4a)

### Native document compiler sysroot downloads

The Ubuntu snapshot returned HTTP 503 for the pinned ARM64 Graphite2
development package. Both sysroots now try the architecture's official Ubuntu
archive first and fall back to a dated snapshot. A full workspace run then
reported HTTP 503 for the retired Expat development package on AMD64. Both
architectures now pin the Jammy security update `2.4.7-1ubuntu0.11` for Expat's
development and runtime packages. The four replacement digests match Ubuntu's
`jammy-security` indexes, and all 40 Bazel entries match the native package lock.

With repository caches disabled and the Graphite2 snapshot URL blocked,
the ARM64 fetch failed before the mirror change and passed with the mirror.
After the Expat update, both sysroots fetched without caches. A second cold
fetch blocked the live Expat URLs and verified the snapshot fallback on both
architectures. The final ARM64 build produced the marker, headers, native
libraries and runtime layer. These checks used `--lockfile_mode=error`.

- [ARM64 fetch before the change](https://app.buildbuddy.io/invocation/eac19a22-bc07-45d4-943b-b40b090476c8)
- [Workspace run reporting the AMD64 Expat failure](https://app.buildbuddy.io/invocation/a36c6a97-8531-441c-8508-52a4c57c4ff5)
- [Ubuntu Jammy Expat security update](https://ubuntu.com/security/notices/USN-9276-1)
- [Cold AMD64 and ARM64 fetch with the Graphite2 snapshot URL blocked](https://app.buildbuddy.io/invocation/b7f470f1-7670-4383-a092-d79a453588f7)
- [Cold AMD64 and ARM64 fetch with the live Expat URLs blocked](https://app.buildbuddy.io/invocation/d84471ad-bdff-4a13-b5dd-396a60529412)
- [Final ARM64 sysroot build](https://app.buildbuddy.io/invocation/38164f25-d2e2-4ad3-94a9-ee717c4f5c4c)

### Vision readiness in the pipeline lifecycle test

The presubmit lifecycle test timed out after publication while waiting for
Vision. An isolated, uncached BuildBuddy replay failed at the same readiness
check. Both failure artifacts show that PostgreSQL answered its in-container
diagnostic query and had zero blocked sessions at collection time. Presubmit
also recorded a connection timeout from the test process during readiness.

The fixture now distinguishes a PostgreSQL connection timeout, an incomplete
schema and unavailable Kafka consumer groups. It still requires all existing
readiness conditions within the same deadline. The regression tests failed
before the diagnostic change and passed after it. The instrumented lifecycle
replay passed the PostgreSQL probe and timed out on Kafka consumer membership.
An independent broker probe detected all four active consumer groups. The
startup-only replay observed Vision restarting, with PostgreSQL and Redpanda
healthy and the Vision groups absent.

A trace of the first restart located the error in the Python Registry client.
The runtime RPCs put the compiled snapshot's immutable revision in
`head_revision_id`, consistent with the Intake client. The
`published_revision_id` field describes authoring state at that historical
snapshot and can be absent or point to an earlier publication. The Python
client now reads the compiled revision and checks both coordinates when
requesting a specific pipeline revision.

With that correction, the lifecycle reached Gateway upload and then timed out
waiting for terminal Vision state and an empty authorization outbox. Registry
writes a tenant marker to the shared notification bucket. Intake now recognizes
the exact `<tenant>/_registry/tenant.json` key as a control-plane notification.
That marker previously entered the ingestion path and failed delegation
validation. Neutralizing the marker at the consumer preserves offset replay
on processing errors for raw objects.

After the targeted regressions passed, the standalone lifecycle test passed
in 823 seconds with `--lockfile_mode=error` and test result reuse disabled.

- [Presubmit lifecycle failure](https://app.buildbuddy.io/invocation/7cce4e6a-05c6-4829-a2bf-a9b8e79d944d)
- [Isolated lifecycle failure before the diagnostic change](https://app.buildbuddy.io/invocation/a35c3083-39ca-4ce3-ad77-ea16fb6ea501)
- [Readiness regression before the change](https://app.buildbuddy.io/invocation/284fbcdc-3803-4853-9900-a8ce412a3779)
- [Readiness regression with the change](https://app.buildbuddy.io/invocation/01814503-272d-45da-b3a9-6c985a320aec)
- [Instrumented lifecycle replay isolating Kafka readiness](https://app.buildbuddy.io/invocation/6e48a4b1-1201-412b-be19-f359fbcf3ec1)
- [Consumer membership probe against the pinned Redpanda image](https://app.buildbuddy.io/invocation/a870bcbd-2d51-4a54-be50-ec5a17d17dfb)
- [Startup-only replay observing the Vision restart](https://app.buildbuddy.io/invocation/76df3b80-b3d3-4500-822d-936ea6078bd7)
- [Exception trace identifying the Registry client](https://app.buildbuddy.io/invocation/13b59feb-6161-496a-8c19-a4f731c9a7b6)
- [Registry revision regression before the fix](https://app.buildbuddy.io/invocation/783f3cfd-7c3b-450e-b584-575d15c6f056)
- [Registry, Vision and E2E support tests after the fix](https://app.buildbuddy.io/invocation/1719b4cc-5445-452f-b101-f4563095dcef)
- [Lifecycle reaching upload after the Registry fix](https://app.buildbuddy.io/invocation/cb0cd0ab-4887-4af9-b8cd-1bef8272a080)
- [Intake reproducing the Registry marker failure](https://app.buildbuddy.io/invocation/4c30aeeb-1cae-47a5-8ef1-f00b80962705)
- [Intake, Registry, Vision and E2E support after both fixes](https://app.buildbuddy.io/invocation/820a8242-f048-4167-ac6e-f7d8075622ad)
- [Intake binary and test targets with strict Rust checks](https://app.buildbuddy.io/invocation/9b612455-7a32-47d9-a7ad-1127e7e4a7ec)
- [Uncached pipeline lifecycle after both fixes](https://app.buildbuddy.io/invocation/4354e6f3-baaf-44c4-8a2d-b8da7c189ee6)

## Kotlin Intake preparation

The migration audit preserved at `551822412:services/intake/MIGRATION.md` covers Rust
at `53cba3239`. The following BuildBuddy runs use that revision plus the
preparation changes. They qualify the isolated Linux x86-64 preview and
the named Rust contracts. Rust was the only deployed publisher at this checkpoint.

- [Uncached targeted run](https://app.buildbuddy.io/invocation/4543ee93-bfc8-41a1-ac88-dccbff748f52)
  passed all 17 targets, including both Quarkus binaries, nine foundation
  tests and three JVM calls to the Rust GOL compiler. The [test invocation](https://app.buildbuddy.io/invocation/8076479e-b62a-4e58-88c4-8aa2681b1115)
  contains per-target logs. All 15 mapped methods had zero missed lines
  and branches. Maximum CRAP was 4. PIT killed 23 of 23 mutants. Dryer
  found zero candidates in five eligible functions.
- [Redpanda and Schema Registry](https://app.buildbuddy.io/invocation/9a82df62-339f-4bb9-bccf-e7c24fdd9ccf)
  ran both Rust fixtures omitted by the ordinary unit harness. They check
  the admitted mail record and two versioned Avro writers on a single node.
- [Coverage and CI CRAP](https://app.buildbuddy.io/invocation/8719a32c-77cd-42c9-b0e4-095c80bceeed)
  passed 471 targets with cache reuse. LCOV included all five production
  Kotlin files. The existing CI report still contains high scores and
  missing coverage warnings outside the preview.
- [Rust engineering checks](https://app.buildbuddy.io/invocation/2eefdd29-b72e-45bf-a5d9-3207352941fa)
  passed. The Python CI lane reported 124 strict diagnostics on both
  [the baseline](https://app.buildbuddy.io/invocation/70cd70db-39fd-45ad-b7a3-a51603de950b)
  and [the candidate](https://app.buildbuddy.io/invocation/a508553a-031f-44c7-b7e7-4f309f13fdf7).
  The [three new Python files](https://app.buildbuddy.io/invocation/2cd7bdb7-392b-465e-92a2-2f4e22d43f3a)
  passed strict typing independently.
- Negative controls rejected [a modified augmentation hash](https://app.buildbuddy.io/invocation/d696b3c0-f78d-4656-8f0f-732ed3941484)
  and [a mandatory test hidden with a manual tag](https://app.buildbuddy.io/invocation/6175ab9e-4915-4300-897a-7609dcb7635a).

These measurements do not establish deployment parity, native Rust ABI
compatibility, multi-node failover or recovery after a partial publication.

## Camel Intake qualification

At this checkpoint the [Camel worker](../../services/intake/README.md) consumed on one
blocking lane and retained the Rust oracle for comparison. Every comparison uses separate services and storage. The
BuildBuddy runs below use Linux x86-64, a patch based on `abe930bcb`,
the pinned Bazel toolchains and isolated test identities. Benchmark
runs add `--config=release`. They do not measure production capacity.

### Admission, delivery and regression checks

- The [first signed candidate](https://app.buildbuddy.io/invocation/a5988723-a9cf-4de8-b435-a4c33c69fe0b) at tree
  `936323111c08fbf20850af1d24f94bc065dd8c2d` passed 31 uncached tests
  before the managed telemetry changes. JaCoCo mapped 110 Kotlin
  methods with zero missed method lines, two missed branches and a
  maximum CRAP of 9. PIT killed 281 of 281 mutations.
- [Rust checks](https://app.buildbuddy.io/invocation/2c445357-2735-4f22-bb70-5144ba6eb2e7) cover the extracted Bronze library,
  permit projection and private protocol. [Source scenarios](https://app.buildbuddy.io/invocation/cfcbc857-444d-4adf-b348-65b62d7dd3e6)
  passed for Rust and JVM. Native failed on the compressed relay.
  [The regression fixture](https://app.buildbuddy.io/invocation/e08b3e71-6281-44e1-8941-98bffea379ef) reproduced that issue.
  [Isolated codec checks](https://app.buildbuddy.io/invocation/ff1675e1-e903-4186-9f95-1e55ed7cc92d) and the
  [Native source and lifecycle rerun](https://app.buildbuddy.io/invocation/c878ccf8-7703-45ea-b4dd-909462b8ccb4) passed after enabling
  Snappy and isolating the executable temporary directory.
- Independent review led to additional checks for changed publication
  pins, late reservations, shutdown after the final response and losing
  the active partition owner. The [failed drain test](https://app.buildbuddy.io/invocation/875e6804-36cb-4c27-ad9c-076cad33ad44)
  and [successful rerun](https://app.buildbuddy.io/invocation/c38d4778-c020-41de-849b-525ee7ef64e0) cover a child exiting with an
  error after acknowledging its last frame.

### Telemetry controls

- [Negative convention checks](https://app.buildbuddy.io/invocation/b1a47118-d7b7-4f48-8b62-6d7088a6d1fd) preceded the
  [five passing Weaver checks](https://app.buildbuddy.io/invocation/cdbaa2a8-0445-4889-acc1-3d44ebf79051). The
  [augmentation check](https://app.buildbuddy.io/invocation/d29a500e-89e0-4eaa-8805-ec98fb5536e1) verified new deployment jars
  against Maven Central. Runtime and deployment locks remain enforced.
- The [fast-jar inventory](https://app.buildbuddy.io/invocation/b8c89269-988d-4cfc-93b5-d7824e40f642) found an identical trace SDK
  under both the SDK and JCTools names. The
  [class-loading control](https://app.buildbuddy.io/invocation/79eb11ba-fa7c-4d2b-81f0-328c23335432) still failed after restoring only
  the library. Rebuilding the Quarkus package index is essential.
- The isolated [Grafana diagnostic](https://app.buildbuddy.io/invocation/3f6f4089-9ff9-485c-af36-3914b21c35d5) returned a missing
  plugin despite successful dashboard provisioning. The
  [standard image diagnostic](https://app.buildbuddy.io/invocation/9b919c9d-7c3b-49ac-86c5-51eda05f8a83) returned HTTP 200 on
  Mimir and Tempo via Grafana and a real query result. These two
  diagnostic commands deliberately stop the fixture before ingestion.
  Use the live tests below for application evidence.
- Review identified a stale cumulative export that could pass the replay
  check, duplicate span identities, loss of the original failure category
  and untrusted W3C vendor state. The corrected checks compare counts
  within each instance and start time, require an unambiguous chain
  and test redaction with a canary. The offset decision remains
  independent of observation success.
- The [negative privacy probe](https://app.buildbuddy.io/invocation/ef74963d-04f9-4c21-9169-a3c8b4f74b5e) found the synthetic S3
  path in four library span events. The binding now discards inherited
  log filters and selects its own spans and shared Bronze warnings.
  The [instrument inventory](https://app.buildbuddy.io/invocation/1295f034-7729-4bff-a1d6-56ad413455ff) also revealed five unexpected
  series across the replicas. The trace and log processor scopes created
  `queueSize_ratio` and `processedSpans_total` in Mimir. They have no
  Intake contract. SDK views remove these instruments at the source.
- The [sparse counter check](https://app.buildbuddy.io/invocation/cf4f2ff7-58ea-40fa-adf1-b256609821ba) reproduces the single-export
  problem in the old queries. Denials and retries now show cumulative
  values. A consumer that restarts may supply only one sample.

### Focused verification

The [final targeted run](https://app.buildbuddy.io/invocation/f180568d-ebc6-4fe4-90a5-ab5d08ace104) passed all 43 uncached Bazel targets,
including both image tests, the production Collector configuration,
Weaver checks, the Gateway, Rust Bronze, Vision, the Kotlin gates and
the E2E support unit tests. The compiler rejection probes and skill
package validation passed in the same invocation. The Kotlin campaign
mapped 113 methods and covered 447 of 447 method lines and 257 of 259
branches. Maximum CRAP was 9. PIT killed all 290 mutations. Dryer saw
15 Kotlin files, 48 eligible functions and no duplicate candidates.
These figures describe the Kotlin campaign. Java adapters have separate
behavior tests. The [Python CI and architecture checks](https://app.buildbuddy.io/invocation/c8ae5832-a4e5-4da4-a622-15b452439006) passed with
122 BasedPyright warnings under the existing CI policy.

The following totals are accepted OTLP points and spans since Collector
startup. Stopping the Collector resets its counters. They measure receipts
across the two SDKs, including cumulative exports. They cannot establish
a delivery count or guarantee lossless recovery.

| Engine | Points before stop | Spans before stop | Points after restart | Spans after restart |
| --- | ---: | ---: | ---: | ---: |
| JVM | 35 | 5 | 53 | 15 |
| Native | 35 | 5 | 62 | 15 |

Both images committed an offset while the Collector was stopped. Both
then reported six inspections in total, passed the full metric name and
label checks, rejected an inbound connection on port 8080 and preserved
the producer, Camel, consumer and object span chain in Tempo. Neither
canary appeared in the Grafana responses. Queries on the existing
dashboard returned positive values for panels 13, 16, 25–28, 35, 37 and
38. The missing-object fixture produced empty vectors for 30–33 and 36
as expected. Admission and frame metrics were observed independently
in the real Vision workload. Positive Grafana values for those five
panels remain unverified.

### Release comparison

The first set predates the managed bridge. The second set uses tree
`874fc80feb284efc51aaf97ee97cc7804220f9ea` after the transport privacy
fix and before the SDK processor series were removed. All six
[isolated comparisons](../../tests/e2e/README.md#camel-bronze-qualification) passed.
Each includes four warmups and 32 measured sequential uploads. Columns
show notification to raw Kafka timestamp differences, upload to observed
Vision command times, and CPU and sampled memory for the entire Intake
container, including the Rust child in both Camel images.

| Run | Kafka p50 / p95 / p99 (ms) | Command p50 / p95 / p99 (s) | CPU (s) | Sampled peak (MiB) |
| --- | --- | --- | ---: | ---: |
| [Rust baseline](https://app.buildbuddy.io/invocation/969e9286-e99a-43a2-bd3b-7b94683f8881) | 171 / 199 / 215 | 5.038 / 5.116 / 5.170 | 1.854 | 52.4 |
| [JVM baseline](https://app.buildbuddy.io/invocation/586fd7a9-3241-4fa7-be6f-ae5929a9156a) | 182 / 436 / 981 | 5.027 / 5.529 / 6.452 | 1.987 | 231.7 |
| [Native baseline](https://app.buildbuddy.io/invocation/d86444a9-baba-4670-93ad-1fa72e6deaf2) | 154 / 189 / 308 | 5.044 / 5.099 / 6.081 | 0.696 | 110.7 |
| [Rust oracle](https://app.buildbuddy.io/invocation/114ec7c9-35d3-4bce-b68d-c394eef74d1a) | 169 / 197 / 218 | 5.029 / 5.152 / 5.159 | 1.857 | 46.8 |
| [JVM bridge](https://app.buildbuddy.io/invocation/4cb00365-9cda-467a-afb9-c9b7ee56b6e4) | 187 / 224 / 251 | 5.032 / 5.102 / 5.210 | 3.474 | 262.8 |
| [Native bridge](https://app.buildbuddy.io/invocation/247b33fd-bf19-44f7-ad34-323c3cdc24ba) | 161 / 187 / 209 | 5.039 / 5.117 / 5.154 | 0.842 | 145.5 |

All runs verified about 0.198 objects per second at concurrency one.
The client includes upload, inspection, Kafka consumer setup and command
observation. JVM used the most CPU and sampled memory in the second
set. Native used less CPU than Rust and more memory. The slowest of
32 observations determines p99. Runner variation, export cadence and
the small cohort preclude attributing changes to instrumentation alone.

### Remaining qualification limits

- The [extended Native CSV scenario](https://app.buildbuddy.io/invocation/7041b4eb-23e8-41f4-a1ff-8e475253dc6c) passed rejection,
  receipt, quiescence and the subsequent 24 Vision projections. The
  [extended Rust scenario](https://app.buildbuddy.io/invocation/d6c1cd6f-a6c8-4a48-b95d-d86bdced008e) reached the subsequent valid
  batch and reported `access_denied` in Vision at `empirical_resolve`.
  The retry and the JVM extension stopped when validation narrowed
  to focused tests. See the [final assessment](#csv-authority-and-evidence)
  for the limits of the historical evidence.
- The [earlier repository run](https://app.buildbuddy.io/invocation/f13cc7d1-ae8a-45fa-82aa-32b50b17c729) hit the runner's one-hour
  limit. The [later run](https://app.buildbuddy.io/invocation/8c73de34-6962-4a30-aa1c-d2ff75bab083) detected the two SDK inventory
  failures before the targeted correction. Remaining E2E work and
  [workspace coverage](https://app.buildbuddy.io/invocation/ccb91bf9-0a26-4a10-9537-472812738bc1) were stopped. The passing focused
  checks did not establish global regression success or production readiness.
  The [cutover review](#bronze-cutover-review) records the later decision
  to retire the Rust executable.

## Governed source acquisition

The [worker and operator contract](../../services/intake/ACQUISITION.md)
covers the changes from `3b74288c9` through `4fea6e064`. The BuildBuddy
runs here use scoped patches on that base, pinned Linux tools and synthetic
credentials. The following checks qualify individual boundaries. They do
not establish a live production deployment or a full presubmit.

### Discovery and admission

| Boundary | Evidence and limits |
| --- | --- |
| [Catalog](../../platform/ingestion/catalog/README.md) | [Projection and reproducibility](https://app.buildbuddy.io/invocation/8876391a-4829-4ec6-a04c-c27e60cf8b25) cover 393 Camel 4.18.5 components and 94 source Kamelets 4.18.3. [Python checks](https://app.buildbuddy.io/invocation/343bb87b-e8b4-4f13-a848-4a7b34a7b62b) cover the generator. Discovery includes components without read support. |
| Registry and SDK | [Registry checks](https://app.buildbuddy.io/invocation/59169763-da87-43e0-bcb9-38dff3424b84), [Rust gates](https://app.buildbuddy.io/invocation/a4146e16-dcd5-4b8a-ac0d-37f217da3525) and [SDK contracts](https://app.buildbuddy.io/invocation/1b4b2718-7109-4642-bc4a-b381191ad001) cover source lifecycle, tenant isolation, concurrent edits, GOL semantics and inert contributions. The repository fixture uses in-memory persistence. It cannot certify a deployed lakeFS instance or a third-party adapter. |
| Gateway | [All three Gateway targets](https://app.buildbuddy.io/invocation/304b799d-6640-4128-9e36-031b84d47dcf) passed together. [PostgreSQL](https://app.buildbuddy.io/invocation/08950605-195a-434e-a637-a01c85d2d372) exercises contention, lease expiry, replay, generation changes and a shared selection budget. [Admission checks](https://app.buildbuddy.io/invocation/9354b071-d5dd-4e9b-b3ad-19448dd1e058) include current owner, group classification, publication, worker and tenant checks. [Rustfmt and Clippy](https://app.buildbuddy.io/invocation/b262bc74-a353-4336-981b-594629e62440) cover the binary and three test targets. |
| Delivery | [A regression](https://app.buildbuddy.io/invocation/6c083ea9-df7d-4d5a-adaa-43034c1bed5b) exposed a revoked source waiting indefinitely between publishing attempts. [34 upload tests](https://app.buildbuddy.io/invocation/888402c9-152f-4010-aa60-82b85445cee3) check quarantine, idempotency, locator authentication, revocation and subsequent valid delivery. Invalid locators remain denied. An authority outage remains retryable. |
| Studio | [Frontend gates](https://app.buildbuddy.io/invocation/62e83eb3-a914-4f96-8d80-bcbcf37c0bd6), [four browser cases](https://app.buildbuddy.io/invocation/3f750bd7-67ae-4488-af89-1c974b48065e) and [final copy and controls](https://app.buildbuddy.io/invocation/9bea811c-dcbd-47a0-bb80-658133a3338c) cover desktop and mobile, field limits, denial and emergency revocation. Browser responses are simulated. [Juniper](https://app.buildbuddy.io/invocation/1253009c-9a5c-4c2b-8574-cc1f87d945c1) separately executes the resolvers with synthetic principals, including hidden coordinates and a stale edit. |
| Workload isolation | [Kustomize](https://app.buildbuddy.io/invocation/0f210e47-824d-42ec-afdd-85fca975b687) and [policy checks](https://app.buildbuddy.io/invocation/2d8ddd75-bf1a-469a-9b5d-2a47a7451f37) cover an opt-in manifest. Verify the [network and mount prerequisites](../../infrastructure/kubernetes/acquisition/README.md) on the destination cluster before activation. |

Studio configures logical connections and selection aliases from typed
grants. Upstream parameters are discovery information. Only operators
provision credentials, endpoints, approved selections and private workloads.
A retention declaration needs enforcement in the storage lifecycle.
A successful probe authorizes no downstream operation.

### Reader, runtime and quality checks

- [39 uncached targets](https://app.buildbuddy.io/invocation/07d77218-ee04-4331-a341-b0a7dc4a9584) cover the
  38 built-in reader profiles, generic adapter, worker, reconciliation,
  telemetry, strict Kotlin rules, ArchUnit, Detekt, ktlint, KDoc, Dryer,
  JaCoCo, PIT and negative controls. [Compiler diagnostics and inventory](https://app.buildbuddy.io/invocation/1442221d-152d-4322-bf38-9f79202c7b78)
  check the mandatory targets. The inventory includes E2E targets without
  executing them. [Architecture](https://app.buildbuddy.io/invocation/5bcbfaaa-2937-4c02-be62-2a2dc7cc86c9)
  checks dependency direction.
- [JaCoCo](https://app.buildbuddy.io/invocation/8ebfca7e-1d04-43d3-9058-262f3a584bd4) ran 67 tests,
  measured 168 Kotlin methods, missed zero executable method lines and
  [ten branches](https://app.buildbuddy.io/invocation/d2ed4c63-a98c-4b0d-b98e-81753c4d25c1), with maximum CRAP 9. PIT killed 461 of 461 generated
  mutations. The four Kotlin libraries are the measurement boundary.
  Java protocol adapters, Rust, the generated image and external
  processes have separate tests. These figures cannot describe their coverage.
- [Control channel fuzzing](https://app.buildbuddy.io/invocation/907086a9-f3d9-48c4-a924-fb906a9af116)
  mutates and truncates assignment bytes with a fixed seed. Independent
  Rust and Java fixtures agree on request and response vectors.
  [WebSocket](https://app.buildbuddy.io/invocation/f0e972bf-f856-473f-af00-2939082a0de9)
  passed 20 repetitions after fixing premature peer closure.
  [MQTT](https://app.buildbuddy.io/invocation/066f081e-46e3-4d87-b6b0-10dbb02b689f)
  reproduced a Paho teardown race in five trials. [Ten repetitions](https://app.buildbuddy.io/invocation/fccb1364-0b16-4422-809f-780d20af89ad)
  passed after joining receiver tasks before closing the session.
- [Redpanda](https://app.buildbuddy.io/invocation/ee575a6e-081f-4e58-a703-ff42d6a40069) exercises
  Snappy snapshots on a fixed partition without a group commit.
  [Storage](https://app.buildbuddy.io/invocation/f8235e03-9811-4c7d-b318-548c78f6e3e1)
  uses disposable PostgreSQL and SFTP servers and a simulated S3 HTTP peer.
  [GTFS](https://app.buildbuddy.io/invocation/7dd5765c-f9c6-411b-a564-407fb51dabd8)
  rejects inconsistent ZIP offsets, sizes and checksums. These are JVM
  reader tests. No production provider, industrial device, financial
  consent, media license or live plugin was supplied.
- [Weaver and signal tests](https://app.buildbuddy.io/invocation/1fd8093e-9253-4210-81d6-4864721f6353)
  and the [dashboard contract](https://app.buildbuddy.io/invocation/4ebd2050-aa18-4c1b-98d0-a8f255c37c2f)
  cover the existing pipeline. [Skill references and fixtures](https://app.buildbuddy.io/invocation/af8599d2-c8ac-434d-a1b9-606c4f753f2a)
  check 21 skills and 31 evaluation definitions. The evaluation scenarios
  themselves were not run.

### Dynamic routes in the packaged worker

The [JVM](https://app.buildbuddy.io/invocation/cea11046-168e-4d2e-a64b-8789a2cc129e)
and [Native](https://app.buildbuddy.io/invocation/c5d66933-cd2c-4d8d-836c-eee5fba03f5b)
fixtures ran the actual non-root entry point against a signed simulator
and seven families of HTTP snapshots. Both filled 32 route slots, replaced
generations, withdrew routes and recovered after errors. Each run verified
70 leases, 65 confirmed captures, 70 traces in Tempo and eight provisioned
Grafana panels. The [fixture contract](../../services/intake/runtime/acquisition/README.md)
specifies the exact drivers and negative cases.

| Engine | First lease (ms) | Receipt p50 / p95 / p99 (ms) | Leases/s | Largest memory sample (MiB) | Collector points / spans at first check |
| --- | ---: | --- | ---: | ---: | ---: |
| JVM | 2397 | 10.13 / 20.57 / 80.10 | 2.51 | 178 | 141 / 68 |
| Native | 482 | 4.77 / 19.47 / 92.49 | 2.55 | 58.71 | 143 / 69 |
| JVM after MQTT cleanup | 2324 | 8.56 / 18.48 / 76.21 | 2.53 | 178 | 141 / 68 |
| Native after MQTT cleanup | 380 | 3.79 / 8.80 / 15.82 | 2.59 | 58.65 | 143 / 69 |

The Collector counters were sampled while the exporter was still
flushing. The trace check ran later. Throughput includes idle sampling
and retries. Memory samples include the whole worker container.
These paced, single-worker observations do not establish peak RSS,
capacity or a consistent tail-latency advantage. The [final paired rerun](https://app.buildbuddy.io/invocation/74dfa0b5-7d50-4efb-95e1-69d924160dd2)
also passed the GOL entry point checks. MQTT does not participate in this
workload. The change in tail latency cannot be attributed to its cleanup.

### Bronze and remaining evidence limits

[Ten targeted tests](https://app.buildbuddy.io/invocation/fce508c9-96b3-43fb-8b21-d0c9c11d984d)
cover the Rust oracle, Redpanda rebalances, shared Bronze preparation,
authenticated delivery, GOL, bindings and Vision. [Four image tests](https://app.buildbuddy.io/invocation/9a514a32-b73d-46dd-a662-70ead73fe5aa)
check compressed input, offset progress during Collector loss and renewed
telemetry in both modes. Panels 30–33 and 36 were empty in that
missing-object fixture. The [later paired run](#measured-delivery-and-observability)
exercised admitted transfers, rejection receipts and retries with a
simulated authority.

The extended Rust CSV failure occurred at `empirical_resolve`.
[Five targeted checks](https://app.buildbuddy.io/invocation/312c7e1b-d5c8-45a6-93a6-753a443c29e6)
validate sanitized phase and authorization diagnostics. Vision refused
the handler after GOL admission opened. The checks do not establish the
cause of the denial. No long E2E comparison or workspace suite was
restarted. The path from Studio through Gateway, storage and Kafka to
Vision was checked in parts. The [cutover review](#bronze-cutover-review) supersedes these release instructions.

## Bronze cutover review

**Goal 4 closes the architectural migration.** At `dd24e8e5` Camel Quarkus
and Kotlin became the [sole Bronze implementation](../../services/intake/README.md)
under `services/intake`. The former Rust consumer and its adapters were
removed. Shared Rust libraries and the private binding still validate
evidence and prepare authenticated frames. They cannot start another
consumer. The [six earlier comparisons](#release-comparison) establish
agreement up to a Vision command for their inputs. The paired image
checks below establish signed delivery and decoding on the canonical path.

**Operational qualification is incomplete. Keep production on hold.**
The paired runs used simulated Gateway and Registry peers. They cannot
establish live policy decisions or durable Vision effects for the current
installation. Require [current path qualification](../../services/intake/MIGRATION.md#evidence-required-before-a-production-switch)
before a production drain. No deployment, image publication, offset reset,
migration of stored state or dual run took place.

### CSV authority and evidence

**Historical attribution closed as indeterminate.** The surviving evidence
identifies the failing step and phase. It cannot identify the rejecting
authority or exact rule. Revisit this incident only if new evidence ties
a decision to the original occurrence. A new failure belongs to its own
run. Historical attribution is not a condition for architectural closure
or for qualifying the current paths.

The [fixture](../../tests/e2e/pipeline_definition.py) assigns
`empirical_resolve` to the admitted pipeline revision, with state symbol
`e2e.lifecycle::IdentityPrototype` and modality `e2e`. The current actor
must still have access to the original raw data and execution rights.
[Gateway](../../services/gateway/src/application/usecases/gol/host.rs)
owns the live worker lease, dependency and publication checks, the pinned
and active policy decisions and settlement. [Vision](../../platform/vision/src/galadril_vision/application/execution.py)
binds the admitted command and can also reject invalid local evidence.

- The [fixture authorities](../../tests/e2e/fixtures/gol-authorities.json)
  and [GOL grants](../../tests/e2e/gol_authoring.py) require the matching
  SpiceDB relationship and Cedar action. The fixture Cedar condition
  permits hours 0 through 23 UTC. The public input floor fits the internal
  Restricted clearances for purpose `identity_resolution`. Live identity,
  source, generation, provenance, compartment, flow and effect constraints
  still apply. The fixture owner with valid current evidence should proceed.
  An earlier successful row confers no authority on the next row.
- [Candidate discovery](../../platform/vision/src/galadril_vision/connectors/postgres/vector.py)
  selects visible prototypes using read permission on `identity_state`.
  [Scientific computation](../../platform/vision/src/galadril_vision/identity/licorne.py)
  uses transfer permission to `identity_compute`. A new prototype requires
  a write to `identity_state` and reauthorization of the staged proposal
  under the execution fence at commit. A transfer can have a null receipt.
  Two authorized writes alone prove neither two prototypes nor a commit.
- The [original Rust run](https://app.buildbuddy.io/invocation/d6c1cd6f-a6c8-4a48-b95d-d86bdced008e)
  recorded one completed resolve and one `access_denied` during `handler`
  after runtime admission. The report had no sink, no authorization outbox
  entry and an empty failure-event list. The interval did not cross an
  hour boundary or exhaust the 900-second admission window. The archived
  [Bazel action](https://app.buildbuddy.io/invocation/2b994def-1495-4c95-8071-c476506f15f6)
  for `//tests/e2e:intake_sources_rust_test` exposed four files. Both
  `test.log` and `test.xml` retain the failure occurrence without a
  Gateway decision, policy reason or trace/span pair. The output manifest
  lists only `integration-performance.json`. Its `diagnostics.failure_events`
  array is empty. The trial harness at `3b74288c` wrote this structured
  report when Bazel supplied the outputs directory, then requested
  Compose teardown with volume removal. No Collector file was archived.
  Both the [Gateway response](../../services/gateway/src/adapters/inbound/gol.rs)
  and [local failure](../../platform/pipeline/src/galadril_pipeline/events.py)
  can carry a random UUID. Its shape cannot identify an authority.
- The [single instrumented repeat](https://app.buildbuddy.io/invocation/008c9d9c-9ea7-468e-a4f9-a898ca981aa9)
  used the historical Rust scenario at `3b74288c` with diagnostics only
  and finished in 435 seconds under a 15-minute limit. One resolve
  completed, another returned `internal` during `execute`, and the
  projection remained at 0/24. Seven effect openings and seven completions
  were allowed, including one identity transfer and two write openings.
  No identity read or Gateway denial was observed. This is a distinct
  failure. The [earlier Native pass](https://app.buildbuddy.io/invocation/7041b4eb-23e8-41f4-a1ff-8e475253dc6c)
  reached 24/24 but cannot explain either historical failure.

#### Confirmed defects and corrections

| Defect reproduced | Guarantee after correction |
| --- | --- |
| Vision wrapped [GOL lookup errors](https://app.buildbuddy.io/invocation/d0c2e251-bbb2-4614-9263-b890816013d6) and [timeouts](https://app.buildbuddy.io/invocation/775823e2-e4ac-4fd8-a1c4-d6d0d399ed81) in a generic identity error. | [Candidate lookup](https://app.buildbuddy.io/invocation/5caa535e-80bd-4df7-8079-22854a5cfccc) preserves GOL errors, upstream occurrences and deadlines. A failed search cannot be treated as an empty catalogue permitting creation. |
| Gateway [misclassified dependency outages](https://app.buildbuddy.io/invocation/d91e71e3-df10-487f-ad7e-4a2799056d91) during storage metadata checks and SpiceDB provisioning. | [Gateway tests](https://app.buildbuddy.io/invocation/d2e7fa88-7bf3-4dc9-b830-b6c068f6ba1c) distinguish unavailable dependencies from confirmed absence and explicit denial. None of these failures grants access. |
| The trial report could [miss late events](https://app.buildbuddy.io/invocation/24bab841-2a24-432d-849d-980fc64dcf2d) or [retain stale attribution](https://app.buildbuddy.io/invocation/39dc7b9c-3dbc-4b58-93eb-1d0515ef75f2). | [Five focused targets](https://app.buildbuddy.io/invocation/4032164e-ebc4-48e1-a15f-81319f3fa741) cover a single final Collector snapshot, conflicting spans, missing evidence, unknown values and dependency or invariant failures using synthetic records. |

These regressions establish defects in classification and reporting.
None proves which decision produced the original failure. No grant,
fallback authorization or policy exception was added.

#### Distinguishing worker failures

The [component test](../../platform/vision/scientific_worker/tests/test_resolution_authority.py)
binds the published resolver to the trial DAG, the deterministic inference
fixture and two distinct rows from the first treatment arm. It uses the
native LI-ESKG resolver, the pinned trial PostgreSQL image and the GOL
client. A test transport supplies permits and injects one fault per case.
The controller claims are synthetic. Record keys, timestamps, admission
handles and actor state from the original run are unavailable. These
checks characterize failure handling without replaying the full pipeline.

The [historical run](https://app.buildbuddy.io/invocation/1287e5b0-2d96-469d-9c77-fac5f17f135a)
restored the `3b74288c` version of `compute/tasks.py` on the runner
and verified its Git blob before testing. Four assertions failed and
eight passed. The first row committed in every case. The table shows
the second row's worker result and the number of journal entries left
across both rows.

| Injected fault | Historical worker result | Journal entries |
| --- | --- | ---: |
| Read refused at opening or completion | `internal/execute` | 1 |
| Read unavailable or timed out | `internal/execute` | 1 |
| Transfer refused at opening or completion | `access_denied/handler` | 1 |
| Staged write refused at opening or completion | `access_denied/handler` | 1 |
| Missing write receipt rejected locally | `access_denied/handler` | 1 |
| Exact staged write refused at commit authorization | `access_denied/handler` | 1 |
| Settlement refused after database commit | `access_denied/handler` | 2 |
| Concurrent tenant owner | `concurrent_conflict/handler` | 1 |

[All 12 cases passed with the correction](https://app.buildbuddy.io/invocation/a099ebd3-0860-487e-8c0e-f52762842f07).
Vision preserved the upstream occurrence for both read refusals and
the unavailable dependency. The injected timeout became
`deadline_exceeded/execute`. Vision assigned a local occurrence when
the client rejected a response missing a required write receipt.
[Eight related targets](https://app.buildbuddy.io/invocation/3796813c-f761-4d99-896a-0060021593f4)
covered command execution, candidate resolution, database ownership,
the worker, controller and trial fixtures. An [earlier component run](https://app.buildbuddy.io/invocation/8ebdd634-aee2-404b-9e20-42fa72fa2277)
timed out during setup under a 155-second test limit. The successful
run spent 217 seconds in database setup and finished the test in 219
seconds. This timing is unrelated to the pipeline's runtime deadlines.
The [final run](https://app.buildbuddy.io/invocation/fbff26f4-8090-44b0-b8d0-10ea6ff5a163)
passed all 12 cases again after qualifying the fixture imports for
static analysis.

The [Rust controller tests](https://app.buildbuddy.io/invocation/fc8ff006-9fd1-4a4f-b371-c613a94a9159)
exercised the other side of the worker protocol separately. They passed
122 cases, with three broker-dependent cases ignored, and passed the
targeted Rust engineering build. The [controller](../../platform/vision/rust/src/application/worker/service.rs)
defers an uncommitted ownership conflict. A matching committed identity
result takes precedence over a later settlement failure.

#### Interpretation of the original denial

- **Excluded as direct explanations under the tested contracts.** The
  recorded phase follows runtime admission. The interval excludes an
  hour rollover and exhaustion of the 900-second admission window.
  It does not exclude expiry of an individual effect permit. Historical
  discovery failures surfaced as `internal/execute`. Tenant lock contention
  led to deferral. A settlement refusal alone cannot explain a persisted
  denial when the matching committed journal entry is available.
- **Still compatible.** Gateway could have refused the opening or
  completion of a computation transfer or staged write, or the fresh
  authorization of that exact write before commit. Vision could also
  have rejected missing write evidence locally. All yielded the same
  worker code and phase. The archive cannot select among these paths,
  distinguish a dependency failure from a policy decision, or implicate
  Cedar, SpiceDB, a particular GOL rule or the former Intake engine.
- **Limits of the comparison.** The instrumented repeat returned a
  different code and phase. Its allowed operations do not reconstruct
  the initial request. The earlier Native success establishes only that
  run's outcome. Neither result changes the requirement for a fresh
  authorization on every protected operation.

For current runs the [trial diagnostic](../../tests/e2e/environment.py)
requires a unique matching Gateway occurrence and trace/span pair before
reporting a bounded phase or policy reason. Never infer a decision from
a nearby request. No raw identifiers, policy inputs or exception bodies
belong in this report. The two Camel
CSV targets were [analyzed without execution](https://app.buildbuddy.io/invocation/d5ccc11f-6ca6-4de0-b889-b2c4006bbf35).

### Admission, isolation and deployment

The [reader matrix](../../platform/ingestion/catalog/README.md) separates
catalog discovery, installation, tenant authorization and simulator or
provider qualification. [Both OCI inventories](https://app.buildbuddy.io/invocation/28bc4874-9034-4a19-851c-a9a58bf3aaa3)
resolved eight of 393 schemes and registered zero of 94 upstream source
templates. Only the two private templates are enabled by this check.
JVM permits 38 built-ins plus the plugin adapter, Native six plus the
adapter. Seven simulated snapshot families ran on both. No real provider,
device or plugin deployment is qualified.

- [Two failing multitenant cases](https://app.buildbuddy.io/invocation/c1071946-542c-4453-97be-1cbc347c9aa2)
  exposed mutable upload authority and lost source fences.
  [PostgreSQL regressions](https://app.buildbuddy.io/invocation/5441060f-fcfc-4710-8704-cf11e8a4c63a)
  cover immutable authority across retries, the last quota slot, concurrent
  revocation during finalization, generation watermarks on rejected
  receipts, expiry, restart and replica replay.
- [Worker and policy tests](https://app.buildbuddy.io/invocation/dcbe9340-2f4d-409e-b59f-afe601eeebe0)
  exercise separate worker sessions, overlapping aliases, exact leases,
  response loss, control origin substitution, configuration injection and
  reflected credentials. The [worker boundary](../../services/intake/acquisition/worker/README.md)
  still requires independent egress controls on DNS results and broker
  advertisements. A fixture cannot certify secret erasure from a JVM heap.
- [Permit tests](https://app.buildbuddy.io/invocation/7515e3aa-075e-4199-8839-fea277c8fccb)
  require exactly one v2 header. [Publication and binding tests](https://app.buildbuddy.io/invocation/7c7e65a4-a469-41fb-9773-2c3357ad92a1)
  and [projected schema checks](https://app.buildbuddy.io/invocation/525121c7-9334-4aca-aa5f-0e95348cfa27)
  cover the writer requirement, scoped profiles and Kubernetes-style
  symlinks on disk. A [review regression](https://app.buildbuddy.io/invocation/8bcd5bdb-dc6d-4a41-be0a-af4b6dd87d68)
  caught divergent Avro path aliases, a missing before-restart comparison
  and a peer block inconsistent with its publication. All [six regression
  checks](https://app.buildbuddy.io/invocation/de8eef25-c348-4157-81b4-8f67f8e21570)
  passed. The [25-target rerun](https://app.buildbuddy.io/invocation/7a7e4326-efb4-4355-9c0e-713ba4150855)
  includes Gateway, SDK, Bronze, Redpanda, Vision security, SpiceDB contracts
  and fixture tests.
- [Image checks](https://app.buildbuddy.io/invocation/c30e0b8a-4c1c-4cda-802b-5c49d6d10663)
  cover JVM amd64 and arm64 layouts and Native amd64. Execution was on
  Linux amd64. [CI publication targets](https://app.buildbuddy.io/invocation/974b56eb-df7c-4c0a-bce8-8f8f581c8ad9)
  were built or analyzed without pushing. The [deployment checklist](../../infrastructure/docker/INTAKE.md)
  requires production credentials, ACLs, mount and network verification.
  The generated disposable profile reuses RustFS administrator credentials.
  No live cluster isolation or hardware result is implied.

### Measured delivery and observability

The [final paired run](https://app.buildbuddy.io/invocation/5709497e-0e04-4d85-a74c-18628ecb7498)
used non-root images, RustFS, Snappy notifications, Redpanda, a synthetic
Gateway and Registry, and the production Vision decoder. Both verified
82 signed observations. The peer validates evidence and exercises the
real permit client. It cannot certify live decisions or durable effects.
The [workload definition](../../services/intake/runtime/observability/README.md)
specifies CPU and RSS sampling, sampling gaps and exact receipt checks.

| Engine | Launch to assignment (ms) | Queued | Burst (ms) | Frames/s | CPU (s) | Peak sampled RSS (bytes) | Read to receipt p50 / p95 / p99 (ms) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| JVM | 3858 | 38 | 4426 | 17.17 | 1.200 | 269361152 | 63 / 69 / 71 |
| Native | 451 | 38 | 4048 | 18.77 | 0.690 | 142151680 | 57 / 62 / 63 |

The burst includes 76 frames and a 1.5-second stall on the first read.
The latency cohort has 37 ordinary objects and excludes queueing, the
stall and offset commit. CPU and sampled RSS include the Rust child.
Shared pages may be counted twice. An [earlier paired run](https://app.buildbuddy.io/invocation/d48f9728-1c20-4be6-a083-2d0c81da1a8d)
measured 17.39 and 18.40 frames/s respectively. These finite backlogs
and the 32 occupied route slots below do not establish sustainable
capacity, a saturation threshold or a production latency objective.

| Engine | Collector points / spans before stop | After restart | Worker first lease (ms) | Worker receipt p50 / p95 / p99 (ms) | Leases/s |
| --- | --- | --- | ---: | --- | ---: |
| JVM | 35 / 5 | 53 / 15 | 3404 | 12.62 / 39.94 / 135.83 | 2.48 |
| Native | 30 / 5 | 53 / 15 | 384 | 4.85 / 8.34 / 18.96 | 2.57 |

Collector totals above are Bronze samples on either side of a counter
reset. Export timing and repeated cumulative points prevent using them
as delivery counts. The separate [packaged acquisition runs](https://app.buildbuddy.io/invocation/48e8ba35-145e-4c11-a261-82f10b4f43e5)
verified 32 occupied routes, replacement and retirement, 70 signed leases,
65 confirmed captures, 70 distinct traces and eight acquisition panels
per image. Throughput includes idle and recovery intervals.

- [Weaver and contract checks](https://app.buildbuddy.io/invocation/f19fea9e-9279-4ee5-b16f-bedff5e95a82)
  passed. Grafana queried the provisioned Mimir panels 30–33 and 36
  with positive read, reservation, rejection, retry and frame activity.
  The [probe](../../services/intake/runtime/observability/probe.py)
  rejects duplicate operation/outcome series. Before replay it verified
  42 successful reads, 40 completions, 80 transfers and publishes each,
  two malformed batches with confirmed rejections, one retry and 44
  commits for the measured instance. The last two frames arrived on replay.
- Tempo preserved the upstream W3C parent and the dispatch, messaging
  and object chain for admitted, denied and malformed inputs. Private
  canaries were checked in the complete responses. The offset advanced
  during Collector loss and during suspension of Mimir, Tempo and Grafana.
  A separate Loki interruption did not prevent processing. Grafana found
  the unsettled notification warning in Loki after recovery. No claim
  of lossless telemetry follows from offset progress.
- A Gateway 503 forced exit with offset 51 uncommitted despite a denied
  sibling. The before/after journal shows both objects on each attempt.
  A fresh consumer obtained a new grant, settled the notification and
  committed offset 52. This validates replay under the simulated authority.

Keep JVM as the default for reader and architecture coverage. Native
showed lower CPU, RSS and startup time for these inputs. Select Native
only for a verified amd64 workload whose complete reader set is admitted.
Managed heap gauges do not measure RSS. A denied grant, rejected object,
unsettled attempt and confirmed publication are different outcomes.
See the [Grafana guide](../../docs/src/operations/intake_dashboard.md).

### Engineering evidence and exclusions

The BuildBuddy runs use scoped patches on `3b74288c` including the
intervening source acquisition changes. Results describe the indicated
target sets at the time of each check. They are not independent counts
of unique tests or a single full presubmit.

- The [first canonical batch](https://app.buildbuddy.io/invocation/c733420f-183b-4e4e-85e2-8d3ec49b9d15)
  passed 49 targets with one Kotlin style failure. The [13-target
  correction](https://app.buildbuddy.io/invocation/aeebabc3-07d4-4d23-a093-d5f1a9c2694e)
  passed ktlint, Detekt, Dokka, Dryer, negative controls, coverage and
  PIT. The foundation suite passed 74 tests. PIT killed all 462 generated
  mutations. JaCoCo mapped 169 methods with maximum CRAP 9 and zero
  misses in 703 method-line counts. Counts can overlap. This campaign
  covers the four Kotlin libraries described by the [measurement
  rules](kotlin/metrics/README.md), excluding separate Java reader bodies.
- Seven of 427 branches remain uncovered. [IntakeMain](../../services/intake/src/main/kotlin/galadril/intake/composition/IntakeMain.kt)
  accounts for two at command selection and one at the VM shutdown guard.
  [AcquisitionAdapter](../../services/intake/src/main/kotlin/galadril/intake/adapter/AcquisitionAdapter.kt)
  has two nullable ID/token guards on validated Java jobs and one each
  for a null poll list or observation from non-null Java contracts.
  [Entrypoint tests](../../services/intake/src/test/kotlin/galadril/intake/IntakeMainTest.kt)
  and [adapter tests](../../services/intake/src/test/kotlin/galadril/intake/adapter/AcquisitionAdapterTest.kt)
  exercise invalid arguments, missing control, shutdown, cancellation,
  transport failures, foreign leases and replay. No production guard or
  coverage threshold was removed to increase the percentage.
- [Compiler and source ownership](https://app.buildbuddy.io/invocation/6cd6044c-424a-41d0-aa32-f7626486772e)
  ran after staging both sides of the move on the ephemeral runner.
  [Architecture](https://app.buildbuddy.io/invocation/5f533cbd-f47b-44d2-a1c2-dc8c191f8d55)
  and [24 contract and integration targets](https://app.buildbuddy.io/invocation/de8e2285-de74-4013-8f33-814424329031)
  passed. The [binding trace check](https://app.buildbuddy.io/invocation/d8ebafe4-8962-477d-85f1-bb4fbd98f171)
  lost events in two of 16 concurrent test runs. After serializing test
  subscriber setup, [40 repetitions](https://app.buildbuddy.io/invocation/ea0e6151-274b-45a3-9606-2f2f299daa37)
  passed.
- [Dependency locks](https://app.buildbuddy.io/invocation/9d47e1a6-abf3-4711-b0a8-82a0580db290),
  [targeted Rustfmt and Clippy](https://app.buildbuddy.io/invocation/7ac652e6-d03f-4257-997d-8d5401e59f6f),
  [fixture formatting](https://app.buildbuddy.io/invocation/827de1af-f1be-4407-9d6e-2a7b91468713)
  and [five Rustdoc targets](https://app.buildbuddy.io/invocation/1b838e18-827b-4ee0-b05e-ef711bc84b57)
  passed. [Rust negative controls and quality gate tests](https://app.buildbuddy.io/invocation/a90772fa-301d-4058-8f6a-94ede7aba355)
  verified expected diagnostics. The [cutover Python CI run](https://app.buildbuddy.io/invocation/f0a032ed-9b13-43d3-9345-e0470f38b81a)
  and [worker follow-up](https://app.buildbuddy.io/invocation/49d94c10-429e-48bd-b2cb-faedb581eaa8)
  passed Ruff and each reported 122 BasedPyright warnings under the CI policy.
  None named a Python file changed in this review.
  [Skill validation](https://app.buildbuddy.io/invocation/147de418-e67d-4a47-ace1-393712b71fad)
  checked 21 skills and 32 evaluation definitions without executing those
  scenarios. A [relative-link check](https://app.buildbuddy.io/invocation/e63fb79f-8e0d-48fb-8faa-166c2193a0e8)
  found no missing path in 378 references across 55 changed documents.
  The [worker report check](https://app.buildbuddy.io/invocation/96e713b0-3f37-4fe8-8f7b-3e97cc6aa353)
  resolved all 30 local links in the reviewed Intake sections at that revision.
  The [integration documentation check](https://app.buildbuddy.io/invocation/a889fa2c-29a9-4f44-a1e6-a858cfae9809)
  resolved 354 relative references across 50 documents, including the
  updated release criteria.

Independent reviews covered the wire and restart contracts, Gateway,
Vision, deployment, build gates and telemetry. Follow-up review found
no remaining issue in the specific alias, peer, replay, availability and
deadline corrections. The resulting evidence supports integration of the
single implementation. Production activation remains on hold.
The targeted campaign included one authorized CSV repeat. It excluded
further long E2E runs, the workspace suite, global LCOV and CRAP,
repository-wide duplication and Rust mutation campaigns. Automatic PR
checks report their results independently.
