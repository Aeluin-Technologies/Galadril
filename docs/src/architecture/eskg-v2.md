# ESKG v2 in the plugin instance lifecycle

The first consumer is a complete, single-entity GOL observation partition.
Install the [database migration](../../../database/README.md) before enabling
knowledge queries. Keep the existing immutable GOL ledger, signed evidence
pages and source publication history. The [v1 graph](eskg.md) still owns
search, traversal and existing analytical projections. Installation creates
no deductions from those tables and does not migrate historical assertions.

## From an observation to a conclusion

1. Registry approves a plugin release and its business context. The installation
   must have an active GOL source generation. Approval alone grants no read,
   transfer or write access.
2. The producer submits a complete, explicitly reviewed replacement using
   the existing instance command. On a lost acknowledgement reuse the same
   request ID and identical input. Vision hosts can correlate a durable
   inference to its reviewed command with [Capture](../../../platform/vision/README.md#approved-observations-and-certified-knowledge).
   A producer must independently retain the source, publication, model,
   clock and uncertainty evidence under the source policy.
3. Studio and the SDK send the expected revision as a decimal string with
   the existing knowledge selector. An older client can still select the
   current head by omitting the pin. A supplied pin must match exactly.
   Gateway reads committed observations and the named rules from the
   authorized source. It rejects linked records, roles, attachments and
   external assertions for this profile.
4. Gateway checks GOL's independent certificate against the ESKG model and
   its supports. Private evidence binds the revision, writer, original
   command, occurrence order and polarity. Gateway records the input,
   publishes the checked result and reverse dependencies, and rechecks the
   head and current authority before disclosing it. The database role
   cannot advance the authority epoch. A pending record needs an identical
   retry under fresh authority. The outbox records intent only.
5. The existing browser response contains a status, revision, GOL certificate
   and opaque locator. Recovery checks both private custody and the journal.
   A correction using the predecessor locator advances exactly one revision.
   A fresh evaluation starts a separate component at the selected head.
   It cannot repair a missing predecessor. Pre-v2 locators lack a checkpoint.
   Request a fresh evaluation explicitly after upgrade. Keep old evidence for
   audit and never reinterpret a failed replay as an empty result.

A domain binds the installation, workspace, user, definition, query, authority,
audience and first revision. Browser and model reads have separate chains.
The observation profile accepts at most 64 KiB of input and 4,096 tuples.
The shorter limits of the proof store, maintenance manifest, reverse postings
and 16-revision custody interval also apply. Capacity errors withhold the
answer. A fresh query can establish a new baseline without relabeling old
positions.

## Controlled model transfer

An approved root can declare up to 16 ground propositions in
`business_context.model_questions`. Each declaration contains `root`, `name`,
`program`, `predicate` and ordered `arguments`. The name cannot collide with
a selectable scalar on the same root. The [Paths example](../../../tests/e2e/fixtures/paths/galadril_plugins/paths/plugin.json)
illustrates this declaration.

Studio displays the exact proposition. The user chooses one name, a model
and a question. Any change resets consent. The temporary Pengolo generation
pins the selected name, root revision, definition digest and resulting status.
Gateway requires transfer permission to the external model for the entire
input and checks the named program's flow. Scribe receives the answer
through a generation-bound host operation. The provider projection contains
only the revision and the selected name with its four-valued status.
The host supplies no ranker, raw observations or proof in this mode.
Re-reading a generation reauthorizes the answer. Revocation cannot retract
bytes already received by an external provider.

## Release boundaries

The shared database head lock and journal fence protect the private write.
SpiceDB, Registry activation and external delivery still use fresh point
decisions. They do not participate in one distributed commit. Fencing a
domain stops its replay. Reconciliation after rotation requires the owner.
Keep deployments requiring serialized external release disabled. Retain
the private ledger during rollback. Stop new publication and drain readers
before switching back to a compatible service revision.

This profile does not implement arbitrary historical queries, automatic
identity changes, causal identification or cross-package evidence sharing.
The [consumer contracts](eskg-research/consumers.md) describe their additional
requirements. The [qualification scenarios](../../../tests/e2e/fixtures/paths/README.md)
separate the browser and model lifecycle from native pipeline execution.

## Integration evidence

The base was Galadril `1049d1d36` on main. The last application change
was `a5ca1fa94`. Commit `f58556bcc` only changed Registry test setup.
All Bazel build and test actions below used BuildBuddy Linux execution with
local fallback disabled. The two end-to-end tests ran against disposable
services with their own databases. The targeted invocations disabled reuse
of test results.

| Check | Observation |
| --- | --- |
| [Final consumer replay](https://app.buildbuddy.io/invocation/019db618-e93c-463a-9d5c-38695aaa9c3d) | Five targets passed on the application diff. The lifecycle took 632.0 s and the pipeline took 379.2 s, including provisioning. |
| [Compatibility with existing consumers](https://app.buildbuddy.io/invocation/e00aa33d-8cc4-4a42-9256-48ced79912f7) | All three tests passed on `f58556bcc`, covering the official application lifecycle, generic plugin instances and Pengolo checkpoints. |
| [Gateway, journal and browser checks](https://app.buildbuddy.io/invocation/3b887a84-3caa-4efc-93b6-4ba6f1581162) | Eight targets passed including private maintenance and revocation. Gateway reported 841 passes, one ignored test and no failures. |
| [Migration and service contracts](https://app.buildbuddy.io/invocation/67009763-49cb-4165-9c94-09c893a2a23c) | Eight targets passed including byte comparison of the packaged migration, Scribe, Registry, Vision, Studio and SDK contracts. |
| [Chromium extension scenario](https://app.buildbuddy.io/invocation/52b539ee-b796-4893-afec-eac562e1280e) | The extension browser spec passed. The lifecycle separately exercised the actual Gateway in Chromium. |
| [Rust documentation and scoped coverage](https://app.buildbuddy.io/invocation/e27bddea-af66-4a14-b576-0bf1b2ef8fda) | Both documentation targets and eight instrumented tests passed. The repository captured their LCOV with source identity verification. No workspace-wide percentage is inferred. |
| [Registry validation](https://app.buildbuddy.io/invocation/b1115483-7243-494c-9635-b9bebf733baf) and [Rust checks](https://app.buildbuddy.io/invocation/bc3f16bd-1c62-4d1a-9f40-44f20aef0c3e) | Registry tests passed again after replacing two unchecked JSON writes in their setup. Rustfmt and Clippy passed for Gateway and Registry, including both test targets. |

The lifecycle compares maintained and freshly computed proofs through five
revisions, a Gateway restart, a browser replay and a tenant boundary. It
compares the fixture provider's receipt to the exact authorized conclusion
and revision, then withdraws the reader grant and rejects further reads.
The pipeline compares a broker notification to the native tenant ledger,
requires live raw and pipeline grants and checks one revision and activation
after two identical requests. The two scenarios use different databases.
The tests establish neither production model quality nor a single atomic
transaction from Kafka to the model provider.

To reproduce, use the repository's authenticated BuildBuddy configuration.
Run the following on a Linux BuildBuddy runner with the matching checkout.

```sh
bazel test --config=ci --config=release --config=ci-test \
  --spawn_strategy=remote --strategy=TestRunner=remote \
  --noremote_local_fallback --nocache_test_results --keep_going \
  //tests/e2e:knowledge_lifecycle_test //tests/e2e:knowledge_pipeline_test \
  //platform/vision/tests/knowledge:test_knowledge \
  //plugins/tests:frontend_contract_test //plugins/tests:instance_sdk_test
```

### Failed checks and remaining limits

- Early builds stopped on dependency lock drift and an asynchronous Rust
  lifetime error in the journal guard. The lock now reflects the Gateway
  dependencies. The owned publication retains the checked state across
  every transaction stage. Resolving Intake on a macOS client also selected
  different native dependencies. The Linux runner used the approved pins.
- The [independent verifier](https://app.buildbuddy.io/invocation/4019f425-987d-49d0-a37c-640730a9fdf7)
  rejected a changed browser scope even though the first service lifecycle
  passed. The fix restored the published scope and separated the model
  domain. The independent verifier was left intact.
- The [first pipeline run](https://app.buildbuddy.io/invocation/414e01f4-96a6-4b30-9db8-afd592f025b1)
  denied the uploader because the probe encoded the raw resource twice.
  Passing the original key to the existing SpiceDB client fixed the probe.
  Both positive and negative checks then passed under the application role.
- The [first Rust checks](https://app.buildbuddy.io/invocation/68f589eb-027c-4ceb-b904-d9097aaad6b6)
  failed on two potentially panicking test accesses. Both now check the
  JSON object before insertion.
- The default remote runner exhausted its disk while resolving the global
  and Python dependency sets. The next runners requested 64 GB. Strict
  BasedPyright initially reported [135 errors](https://app.buildbuddy.io/invocation/cd60e2e1-325e-496c-b64b-1b3838f2084e).
  Comparing [main](https://app.buildbuddy.io/invocation/00d6324d-c10d-448a-bdb1-6c0e8ce149ac)
  and the [application diff](https://app.buildbuddy.io/invocation/11cab1f8-b7d5-404f-bb90-5c2e72410d50)
  after fixes showed 128 and 127 errors respectively. Every remaining
  diagnostic already occurred on main. None occurred in changed files.
  Architecture and Ruff passed. The repository-wide strict type check
  still fails.
- The [presubmit invocation](https://app.buildbuddy.io/invocation/6c8d1c19-5bfa-47c5-bbd3-422bd8391cb2)
  on `41096044a` reached the [runner's one-hour limit](https://app.buildbuddy.io/invocation/f11ee5c3-6e02-4372-a8e5-de7fcecad726).
  It reported 607 passing targets, including 424 cached results, and
  skipped 30 of the 637 selected by `bazel test //... --config=ci-presubmit`
  with the CI release settings. That invocation remains unsuccessful.

### Presubmit reconciliation

The exact set of 30 skipped labels was compared with successful target
results from the invocations above and below. The final consumer replay on
`a5ca1fa94` covered the two knowledge scenarios. The compatibility run on
`f58556bcc` covered three more. The remaining 25 passed in these seven
BuildBuddy runs on `f58556bcc` with the same presubmit filters.

| Group | Passing targets |
| --- | ---: |
| [Authentication, Studio and proxy](https://app.buildbuddy.io/invocation/301f73dd-f78c-4f43-a64d-7d02d8da43f6) | 4 |
| [GOL, uploads, publication and notifications](https://app.buildbuddy.io/invocation/a67b4be0-fbdb-44eb-bedd-9dcb45942e42) | 4 |
| [JVM Intake, Vision and Bronze](https://app.buildbuddy.io/invocation/2e98e131-f219-467f-b965-f060b641a880) | 4 |
| [Native Intake and Vision](https://app.buildbuddy.io/invocation/c60573d1-0d1a-4f07-ba85-7724bdfc5be3) | 3 |
| [Causal studies and partition inference](https://app.buildbuddy.io/invocation/84884f20-704c-4169-9c77-2b364c653f81) | 3 |
| [Scenarios and decision discovery](https://app.buildbuddy.io/invocation/0a44f9a2-d384-47ac-87e8-a85e95805ae8) | 3 |
| [Models, discovery and the Vision coverage gate](https://app.buildbuddy.io/invocation/f1667af9-3bf6-471c-a15b-12946139a1ca) | 4 |

All 637 distinct presubmit labels have a passing observation across these
revisions. The changes after the interrupted run were the shared Vision
validator names, Python typing and test fixtures. Recheck the exact merge
revision in CI. The presubmit selection excludes periodic, benchmark and
image-layout tags. These results do not authorize deployment or migration
of a live database.
