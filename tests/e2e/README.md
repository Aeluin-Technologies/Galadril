# E2E contracts and failure isolation

Use the authenticated BuildBuddy configuration. The lifecycle uses deterministic
local model fixtures and live HTTP, authorization, persistence, graph ranking
and pipeline orchestration. See [CI workloads and measurements](CI.md) for lane
membership, cache policy and reproduction commands.

Browser actors authenticate again before cookies are captured, so pipeline
duration and earlier browser renewals cannot invalidate a reused snapshot.
Production expiration and authentication limits are unchanged.

## Real-service scenarios

| Test | Contract and independent oracle |
| --- | --- |
| `test_authentication.py` | Real Kratos/Hydra sessions, passkey assurance, tenant claims, signed expiration; an unauthenticated fixture actor cannot invent a JWT. |
| `test_proxy_startup.py` | Shipped read-only Compose configuration mounts, trusted TLS and private proxy endpoints, without loading application models. |
| `test_s3_notifications.py` | A real conditional S3 copy reaches Kafka through the shipped relay; independent of Vision startup. |
| `execution_upload_test` | Each controlled outage must reject the upload at finalization. Only this target enables the `execution-recovery.yaml` overlay via `GALADRIL_E2E_EXECUTION_RECOVERY=1`. Compose waits for the execution listener after controller recovery. A fresh upload through Gateway verifies inspection. No mutation is retried. |
| `pipeline_authorization_test` | Missing, malformed, expired and tampered credentials fail closed. GraphQL inventory requires an explicit disposition for new fields. IAM and conversation CRUD use the real Gateway, and revoked administrators lose access. |
| `pipeline_publication_test` | Real ontology and pipeline revisions, review, denied publication, runtime bindings and retirement. |
| `gol_lifecycle_test` | Real Registry/Gateway with Chromium for GOL authoring and authorized published projections. |
| `knowledge_lifecycle_test` | [Paths](fixtures/paths/README.md) publishes a finite rule program, replays a certified conclusion after Gateway restart, compares incremental corrections with full recomputation and requires denial after revocation. |
| `pipeline_lifecycle_test` | Vision waits for publication without restarting. One Gateway upload goes through S3, Kafka, Intake, resolution and persistence. Verifies upload scope/path denials, derived access and isolation, lineage and caller-linked OTLP traces. |
| `pipeline_empirical_test` | Retail identity, access oracles, randomized-trial causality and retrieval over the live identities. The dedicated benchmark runs all 240 retail and 205 trial rows. |
| `empirical_causal.py` | The pinned randomized trial and independently computed uncertainty/effect are compared with live Amarth results, under per-principal access. |
| `retrieval_lifecycle.py` | Documents bind to live ESKG customer/source-row identities; public search exercises BM25, dense, hybrid and associative modes; outsider results stay empty and document indexing leaves ESKG state/vector counts unchanged. |
| `pipeline_assistant_test` | A fresh causal cohort drives both assistants. Chatbot verifies WebSocket disconnect and ordered replay, scoped search/graph/causal evidence, and persisted provenance. |
| `pengolo_execution_test` | Native checkpoint and real MCP transport on an empty retrieval schema. |
| `pengolo.py` | Draft/idempotency boundaries, project hierarchy and role changes, immutable upload/download and revocation, optional private-graph warning without model evidence, temporary storage/expiry and cancellation. Role revocation precedes browser isolation checks. |
| `dashboard/live.spec.ts` | Real authenticated cookies and catalog response, compatible default selected in the DOM, upload and graph selection, detached inference across reload, terminal completion, mobile layout, shared project/file access, live role grant/revoke and closing a now-forbidden preview. |

## Camel Bronze qualification

The default Intake image runs Camel Quarkus on the JVM. Native runs the
same Bronze route and Rust bindings. Each Linux x86-64 BuildBuddy action
loads exactly one image as the Intake service and uses its own broker
and journal. The fixture creates the notification topic before startup,
preserves the `galadril-e2e` consumer group and mounts a dedicated read-only
[bootstrap](fixtures/intake.yaml) with the Avro schemas. PostgreSQL and SpiceDB
credentials stay outside the Intake volumes.

```sh
bazel test --config=ci --config=ci-test --config=release --nocache_test_results \
  //tests/e2e:e2e_support_test \
  //tests/e2e:intake_vision_jvm_test //tests/e2e:intake_vision_native_test
```

[The workload](test_intake_vision_smoke.py) uses the real Gateway, S3, Registry,
Redpanda, Schema Registry and Vision ingress. The local inference worker uses
a deterministic CPU fixture. The first upload checks idempotent retry and
content conflict. Every release must match its S3-derived UUID, authenticated
publication and exact storage path in the Vision command. The receiver probe
also checks the original content, SHA-256, byte count, source and lineage.
A live admission marker in the released record fails the test. Each frame
must carry the binary CloudEvents headers.
The [broker probe](clients.py) checks transport shape. Vision verifies the
MAC and reads the Avro datum before the command can appear.

The [signal verifier](intake_telemetry.py) follows that record's W3C
parent through the stored Tempo spans. It checks the existing test
Collector's bounded Intake file for resource identity, instrument kind,
unit and allowed dimensions. The Rust broker scope is the sole source of
messaging points for both images. The fixture saves cumulative counts
before each incident and requires a new observation after the
foreign copy and revocation. A repeated export at the same count proves
no new work. The test-only metric file rotates independently of the
protected admission journal.

Exercise the normal OTLP pipeline separately on BuildBuddy.

```sh
bazel test --config=ci --config=ci-test --nocache_test_results \
  //services/intake/runtime/observability:jvm_test \
  //services/intake/runtime/observability:native_test
```

The [isolated fixture](../../services/intake/runtime/observability/hooks.sh)
uses the provisioned Galadril images and configuration on an internal
Docker network. It stops the assigned consumer, commits an S3 absence
on its successor, stops the Collector, requires offset progress, then
restarts collection and queries the [dashboard](../../docs/src/operations/intake_dashboard.md).
The fixture raises ordinary trace sampling for its small synthetic
cohort. It makes no claim of lossless telemetry or production retention.

After four additional warmups, each engine uploads 32 synthetic text objects
sequentially. Compare the two `intake-<engine>.json` test outputs only after
every assertion passes. The producer timestamp difference spans notification
to raw record creation on a common VM clock. The client elapsed time includes
upload, S3 inspection, Kafka consumer setup and command observation.
Throughput includes Gateway journal and final offset checks. The Docker
cgroup sampler measures CPU time, throttling when available and sampled
memory usage including cache for the entire Intake container. It reads
before and after the cohort and approximately once a second during it.
These figures cannot establish the true maximum RSS, saturated throughput,
isolated computation time or production latency.
The p99 is the slowest sample. Repeat on equivalent workers to assess spread.

The consumer then stops with a queued upload. Two publishers contend at
one Registry head. Only the winner deploys. The old upload must settle
without advancing the raw or command log. The restart interval includes
consumer assignment and polling for commit. A copy of trusted metadata across
tenant paths must stop processing before commit. Deleting the foreign copy
allows recovery through confirmed absence. Another outage holds a promoted
upload during live SpiceDB revocation. Progress past that notification must
leave both output logs unchanged. The manual `intake_vision_smoke` runs the
initial JVM proof alone.

Run the structured and lifecycle scenarios on the same isolated infrastructure.

```sh
bazel test --config=ci --config=ci-test --nocache_test_results \
  //tests/e2e:intake_sources_{jvm,native}_test \
  //tests/e2e:pipeline_lifecycle_test \
  //tests/e2e:pipeline_lifecycle_native_test
```

The [source comparison](test_intake_sources.py) requires a committed
attachment notification without a raw delivery or a Vision command.
A structurally valid CSV without the required Avro `content` column must
end in the journal as `rejected` with reason `invalid_records`. The two
Camel images must emit fresh `prepare/rejected` and `reject/success`
observations. The raw and command offsets must stay fixed.
A subsequent 24-row CSV must materialize every expected value with distinct
event identities and authorization links back to the promoted file.
On a terminal access denial, inspect `diagnostics.trial_decision` in
`integration-performance.json`. The scenario waits up to 12 seconds for
Gateway evidence. The report recomputes attribution from the final copy
of the Collector log. A unique occurrence, trace and span establish the
Gateway response. Only matching phases and known reasons can add detail.
Missing or conflicting evidence can leave this field absent or limited to
`gateway`. Never classify an absent event as an allow or a local denial.

The [lifecycle test](test_pipeline_lifecycle.py) pauses Vision, requires
publication in the Gateway journal, restarts Gateway and checks the durable
sink, access decisions, lineage, telemetry and failure handling.

## Plugin applications

Run `//tests/e2e:plugin_instances_test` and
`//tests/e2e:official_plugin_instances_test` on a Linux BuildBuddy runner
with Docker isolation and the CI, release and CI test configurations.
[Prism](fixtures/prism/README.md) covers the generic contract independently
of the official packages. Both targets start Scribe because Gateway only
starts its document indexing worker when Scribe is enabled. Lexical search
checks use the live index and do not qualify a model.

The official scenario combines three operator approval tools' output.
The digests are synthetic and the test loads the installed Python packages
in its test host. Activation of the administrative application requires Law.
The scenario checks the initial denial and then installs the foundation,
records an independent case and activates the administrative application.
Both use the same published ontology but their records remain separate.
It creates the procedural case before Utils activation. The host publishes
the exact packaged GOL files through Gateway,
reserves identities and creates records under live SpiceDB and Cedar
controls. The fixture operator separately grants mailbox authority and
transfer on both the attachment and its linked message. The test expects
the transfer to fail before both grants exist and on replay after revocation.
Replaying the committed request without its source must yield a conflict.
Two different exhibit numbers reference one Library document. A lexical
search scoped to the case must find only that document even when another
authorized attachment contains the same search term.

The scenario records an account with synthetic connector credentials and
disabled synchronization. It checks rotation, stale handle refusal,
mailbox revocation and idempotent occurrence writes. The Utils MIME parser
and synchronization projections supply the fields and exact attachment
bytes. The host reserves identities for this interactive scenario. The
scheduled connector uses separately provisioned identities. Before linking the
file the host checks its digest, rejecting unrelated content. The test runs the
packaged administrative proposal worker with a known passage, submits an
independently reviewed replacement, then starts a new session after restarting
Gateway and Registry. A disposable process uses a dedicated test key to
request one synthetic login via the private listener. It verifies the sealed
response and expects denials for submission, stale revisions and replay.
The process returns no keys or login data to the test host. The owner
then revokes and resumes Law. The administrative application remains
inaccessible until its dependency is explicitly refreshed. Reopening its
original case must return the identical projection, and Utils stays available.
Each `official_plugins` log line reports one stage's wall time in milliseconds,
including network and fixture setup for that stage.
No threshold or percentile is inferred from a single run.

The Law letter test prepares an owner-reviewed request from live GOL sources.
It expects an unknown template to fail closed. This stack does not exercise a
successful PDF compilation, a deployed Vision worker, model inference, an
external mailbox or a browser interaction. It never sends mail. The separate
`//tests/e2e/law_document:pdf_test` target covers the native PDF worker.

## Browser interaction contracts

`test_dashboard.py` uses the same compiled Nuxt runtime and real Ory authentication.
Its Gateway double/page routes isolate UI behavior; they do not prove Gateway
authorization, inference, vector retrieval, or distributed durability.

| Scenario in `dashboard/` | Required behavior |
| --- | --- |
| Anonymous protection | Protected pages redirect; email is the only initial login field. |
| Password/passkey/logout | Transitions preserve the document; reload keeps the session; logout protects it. |
| Enterprise OIDC | Real Polis login and passkey enrollment complete. |
| Member administration | Navigation and direct access both deny ordinary members. |
| Organization/people | Organization opens first; destructive actions require confirmation. |
| SSO consent | Email normalization and detected configuration require explicit consent. |
| People reload | Rotating refresh feedback, completion announcement, and unchanged document identity. |
| Permission round-trip | Visual/code rules preserve opt-in and review. |
| Guided permissions | Choices, filtered access map and UTC rules remain in place. |
| Administration errors | Recovery is actionable and private backend detail is absent. |
| Mandatory passkey | Enrollment opens immediately in a modal and preserves the active page. |
| Session renewal | Only active visible clients renew; protected cookies and identity binding persist. |
| Expired access token | Signed session restores during navigation and reload. |
| Narrow administration | Content remains scrollable and reachable. |
| Directory pagination | Server pages append; fuzzy results are not incorrectly filtered locally. |
| Pengolo catalog before composer | A preloaded catalog also survives drawer-to-workspace navigation and reload. |
| Pengolo drafts/dynamic models | Local draft causes no inference, incompatible models are hidden, identity invalidation closes private previews, and one explicit send persists. |
| Pengolo history | Ten-message pages, attachments and rich Markdown tasks persist without unnecessary complete-history requests. |
| Pengolo interaction | Planning, Ask User answers, further text/tool rounds, and completion remain ordered and usable. |

## Fast fixture and regression checks

| Test module | What its result establishes |
| --- | --- |
| `test_support.py` | Authentication budgets, bounded subprocess cancellation/reaping, teardown preserving the original failure, readiness and publication/configuration/OTLP contracts. |
| `test_chatbot.py` | Replay refuses missing/duplicate/late events, terminal failure stops polling, mutation responses are typed, and optional graph denial requires warning plus no model evidence. |
| `test_chat_model.py` | Cached local fixture drives production Scribe tool loops, scoped arguments, calculator-only requests and library selection/read. |
| `test_causal_fixture.py` | Identity embeddings separate decoys and empirical customers; invalid evidence is rejected; causal workflow fixtures remain tied to source rows. |
| `test_empirical_data.py` | Source hashes, selected retail rows and independent randomized trial estimates are pinned. |
| `test_scenario.py` | Every source row appears once, with the intended principal, cancellation kind and independent visibility set. |
| `test_retrieval_benchmark.py` | Recall counts unique relevant documents; cached local models and recognized facts share grounded source evidence; associative retrieval does not regress against its fixed dense baseline. |
| `test_official_memory.py` | Complete pinned upstream package on 32 fixed questions: dense, HippoRAG and explicit ESKG bridges, with cached local embeddings/reranking; eight source clusters are reported rather than claiming 32 independent samples. |
| `test_upstream_retrieval.py` | Official upstream graph kernel ranking, scoped candidates, explicit live ESKG bindings and missing-binding rejection. This is not a full official HippoRAG service/LLM benchmark. |
| `test_chunking_benchmark.py` | Exact source spans and embedding profiles are preserved across fixed/structural/experimental causal pooling. Eight source-evidence queries do not establish statistical improvement or complete late-chunking support. |
| `test_hotpot_benchmark.py` | Forty attributed HotpotQA distractor questions (20 bridge/20 comparison), two support documents, cached local embeddings/reranking, Recall@5/joint support and paired-comparison math. It does not exercise the live Gateway or compare HippoRAG on HotpotQA. |

Keep expected authorization and retrieval results independent from the service
being checked. Do not accept an outage as a permission denial, increase a timeout
to hide a deterministic assertion, or rename a cached-model measurement as a live
model benchmark. Browser failures retain screenshots and traces; the model
selection failure includes DOM options and the catalog store state.
