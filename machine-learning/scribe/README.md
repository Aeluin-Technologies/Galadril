# Galadril Scribe

Scribe runs PydanticAI agents behind Gateway's authenticated GraphQL API.
The Registry resolves deployments and Gateway dispatches each operation.
Gateway owns conversations, generation events, attachments and authorization.
Scribe holds no database, SpiceDB or S3 credentials. The LaTeX report generator
and embedded mistralrs runtime have been removed.

## Running the service

Provision the [model profiles and workload mounts](../../platform/pipeline/examples/models/README.md).
The deployed entrypoint exposes a single logical alias, `registry`, when the
broker is configured. Without a workload identity it exposes no generation
models. A historical provider setting, personal account or plugin factory
cannot initialize a second route. Do not mount provider secrets in Scribe.

Gateway supplies the tenant over the trusted mesh. Every model turn resolves
and consumes one single-use receipt. `GET /models` describes logical aliases.
Use Studio's **Models & Providers** to view effective deployments, configure
credentials and inspect usage. Omit the model alias and reasoning effort on
ordinary turns. Unknown aliases fail before any provider request.

The standalone server runs with the existing HTTP, sandbox and telemetry
settings. Serve on loopback behind the local proxy or use the ambient mesh
deployment. A workload key file contains exactly 32 random bytes. The path
belongs in `GALADRIL_MODEL_WORKLOAD_KEY_FILE`. The private broker address
belongs in `GALADRIL_MODEL_GATEWAY_URL`. Never publish either private port.

## Model discovery and selection

| Operation | Logical slot | Output |
| --- | --- | --- |
| Chat, Eru and classification | `scribe.generation` | Text or validated JSON |
| Fact extraction and recognition | `document.extraction` | Typed JSON |
| Scanned pages | `document.ocr` | Ordered text lines |
| Retrieval | `document.embedding`, `entity.embedding` | Qualified vectors |
| Passage ordering | `document.reranking` | One relevance in [0, 1] per passage |

A tenant can bind each operation explicitly. Otherwise the tenant's capability
default applies, followed by the platform default. For example, an explicit
chat binding does not select the same provider for extraction. Structured
generation supplies a schema in the prompt and validates the reply at the
consumer. Provider failures never select a different deployment. Scribe
returns a completed text turn only after Gateway revalidates the receipt.

The deployed alias accepts plain text and schema-guided generation.
Ordinary chat rejects native tools, attachments, specialist teams, research
workflows and reasoning controls before provider dispatch. An explicitly
selected server-directed workflow can orchestrate isolated text calls
under the restrictions below. Direct
OpenAI, personal account and vLLM constructors belong to test-only targets.
An account quota event cannot trigger a billed request through this alias.

## Server-directed workflows

The native harness accepts a selected registered workflow, a compatible team
and the host's execution context. A trusted driver schedules immutable task
specifications. Scheduling dependencies do not release reports. Only explicit
input IDs do. A sealed task accepts published drafts and a subset of the
attachment indices authorized by Gateway. It receives fresh dependencies
without a delegation token, web access, plugin toolsets, callbacks, history or
a role directory. Its sole native tool pages its released drafts. Public
sources for these reviewers must be included in the release. The owner can
still retrieve their own archived reports through Gateway reauthorization.

The driver must select and sanitize the communicated draft. The server
rejects recognizable vault handles (including canonical v4 UUIDs), attachment
locators, known credentials and copied lines from unshared text attachments,
including historical ones. Line matching ignores case and whitespace and
requires word boundaries for fragments shorter than six characters.
These checks cannot classify paraphrases or guarantee semantic redaction.
Use public exhibit labels. Never include private analysis in a released draft.

Replay binds the library and web search grants to the task fingerprint.
A batch restores all its child checkpoints and their consumption before
reserving fresh capacity, even if an earlier child was interrupted.

A dedicated task with role `pdf-review` requires exactly one authorized PDF.
The graph reports `pdf_review_mode(index)` as `document`, `projected_text`
or `unavailable`. Storage pins are verified before delivery. A protected
context supplies only anonymized text and keeps the original digest for
checkpoint identity. Visual checks, metadata and signature fields require
separate verification. A claimed MIME type on ordinary text grants no PDF
review. Neither review mode grants research or file tools.

### Explicit Registry text workflow

The authenticated `sendPengolo` mutation can request an installed text
driver through the existing Gateway-owned `POST /generations` path. Select
`modelAlias=registry`, `executionMode=research`, an authorized project with
a registered pseudonymized context, and exactly one official specialist ID
from `pengoloAgents`. Start a new conversation with a pseudonymized prompt.
The caller must supply the driver's required parameters in that text.
No prior chat, recovery source, files, web, library, custom instructions,
plugin root or memory can accompany the request.

The plugin must opt in on its installed `WorkflowToolset` by declaring a
`text_workflow_skill` and an asynchronous `run_text_workflow(graph, prompt)`
returning only the public text. Its specialist must require that plugin's
single workflow algorithm and only mediated MCP dependencies. MCP authority
is unavailable to the driver. Ordinary Registry chat and `/runs` retain
their text-only restrictions. Disabling `workflow_delegation` disables the
driver. The Gateway stores a fingerprint of tenant, generation, context,
official skill and prompt. Scribe checks that fingerprint against live
Gateway authorization before inference and again before publishing.
The capability allows only the control read and scoped task checkpoints.

Trusted in-process callers can also use `registry_workflow(runtime, request)`
under a verified model tenant. The caller must already own the generation
and join all children before leaving this asynchronous context. The
adapter never sends those capabilities to the model. It rejects attachments,
external research, conversation history and native tool calls. Each task is a
single text completion through the admitted Registry slot. Inputs are split
into messages of at most 16,384 characters without summarization. The adapter
budgets input bytes plus message overhead and the full output allowance.
It rejects monetary limits because this slot returns no billing evidence.
A text-only result cannot certify unavailable sources, exhibits or a PDF.

Gateway owns generation state. Replaying a task requires the same task,
released inputs, registered instructions, admitted evidence and execution
scope. Interrupted work retains consumption. Scope fingerprints from earlier
server versions lack those pins and require a new revision. Historical
checkpoints stay intact. The broker and state transports are exercised with
synthetic HTTP responses in `//machine-learning/scribe/tests:registry_workflow_test`.
This test provides no evidence of tenant activation or live model quality.

## Tools and data access

The agent harness owns PydanticAI tools, sandbox limits, MCP toolsets and authorization checks. An adapter must support a requested operation before Scribe can expose it. The native loop runs typed `search`,
`graph` and `causal` tools in
parallel. Gateway supplies a short-lived generation capability outside tool
arguments and checks the actor, conversation, tenant and live Loth permissions
on every call. SQL and Cypher are fixed, parameterized adapter operations.
Ontologies retain their labels without giving the model executable queries.

Amarth analyzes its complete tenant-scoped dataset. Access to an entity's causal
summary is checked against that entity's view permission. The model receives
root statistics, never source identities, raw inputs or a complete causal chain.
Raw search and graph evidence retain their own independent permission checks.

`run_python` provides the calculator and Python sandbox using the pinned Monty
interpreter in isolated worker sessions, with
memory, time, recursion and output limits. Host files, network access and host
callbacks are unavailable. This is a Python subset, not a full CPython runtime
with scientific packages installed.

For Internet or other external tools, configure `SCRIBE_MCP_URLS` as a JSON list
of trusted HTTP MCP endpoints. The native PydanticAI client manages these
sessions. Tool names are prefixed by server; Gateway capabilities are never sent
to MCP servers. External servers must own their separate credentials and be
approved destinations for the data included in their arguments. No external
MCP endpoint is enabled by default. Gateway write operations remain outside the
available tools until their action and idempotency policies are defined.

Optional service errors produce a failed tool result so Pengolo can continue
with independent authorized work and explain the unavailable operation. Raw
exception messages, backend response bodies and credentials are excluded from
that result and its OTLP diagnostics. Cancellation, approval/deferred-tool
control flow and shared run limits retain their native PydanticAI behavior.

Unavailable extension factories, connections and discovery are omitted from the
model's choices. A failed call temporarily removes that tool. A 15-second
cooldown permits rediscovery on a later model step: external toolsets reconnect
and list their tools, while native tools become eligible for a fresh authorized
request. Discovery performs no tool action and does not replay the failed call.
Availability state belongs to one run; each new generation discovers services
again, so recovery requires no Scribe restart and cannot affect another tenant's
tool choices.

The regression tests exercise the real PydanticAI loop with refused HTTP
operations, malformed compiler responses and failed extension initialization.
`tool_recovery_transport_test` starts an actual MCP server after initial failure
and also restores a plugin backend within one run. It checks fresh sessions,
absence of automatic action replay and absence of Gateway delegation headers.
A cold Licorne wheel build
uses the repository's `rbe_network_linux_x86_64`/`rbe_network_linux_arm64`
execution platforms to fetch its Cargo dependencies; tests are not switched to
local execution.

## Request budgeting and structured answers

Before each coordinator or specialist request, Scribe estimates the visible
instructions, Skills, function schemas, history, evidence and media. It
calibrates changes against the last reported input size. The planner reserves
a verification pass when affordable and a closing answer with room for
reasoning. When only synthesis fits, it disables further tool choices for
text answers. Provider usage limits still apply. The estimate cannot predict
the size of a future tool result or hidden provider framing.

Identical document hits within the same request point back to the first
full result by tool call, position and digest. Protected results and separate
source identities remain intact. Evidence archives retain originals.
OpenAI Responses cache routing keys belong to a single agent run. They never
encode an actor, tenant, document or query. Cached input counts in full for
limits. Reuse across unrelated requests is neither assumed nor required.

For selected GOL facts, Pengolo binds a temporary conversation to a root,
revision, definition digest and consented field names. Gateway checks scope
and transfer authority on each read. A changed or unavailable selection
aborts the next model request. The source of record remains in GOL with its
roles and links to the original documents. The model receives no reusable
access grant. Reopen through the current authorized context.

A Pengolo project can request a single data object by setting its entire
project instruction to a media type line and a closed record shape.

```text
application/json
{"result":"string","evidence":[{"reference":"string","verified":"boolean"}]}
```

All keys are required. Scalars accept string, boolean, integer and number.
One array entry describes the element type. Depth is limited to four and
each object to 32 ASCII identifier keys. Schema references and arbitrary
keywords are unsupported. Compatible OpenAI Responses models receive a
strict native schema. Other providers receive the preference as instructions.
Clients must independently validate values, evidence membership and permissions.

The optional OpenAI model setting `reserve_structured_output` defaults to
false. It requires declared support for medium and low reasoning. On the
reserved final synthesis turn of a structured research run, after at least
one prior request, it changes medium effort to low. This trades deliberation
for answer space inside the same output allowance. It does not change the
model, total tokens, request count, cost ceiling or timeout. Evaluate factual
and legal quality separately before enabling it for a deployment.

For structured research, a deployment can declare a per-model
`structured_window` with integer `context` and `output` limits matching the
provider. The finite cumulative run budget is then shared by all requests.
The planner subtracts actual spend, the forecast of the next input and a
reserve for verification and writing. Each request can use the remaining
balance up to the provider's context and output limits. The closing answer
can use the entire projected balance. Only actual usage is charged on the
next turn. The ordinary per-call setting remains a forecast reference in
this mode. Other modes and models keep the per-request ceiling by default.

A shape cannot request additional tools or authorize a write. In registered
execution contexts the caller handles rendering for this format.

## Conversations and reconnecting

Use authenticated `ask` subscriptions on Gateway's `/graphql` WebSocket route.
Messages support owned S3 image, audio and PDF references; media support also
depends on the chosen inference model. Gateway checks the object and generates
a short-lived URL when preparing a run. PostgreSQL retains object keys.

A Gateway worker persists output independently of the subscriber. After a
disconnect, query `generationEvents(conversationId, generationId, after)` and
follow its monotonically increasing sequence, in pages of at most 64 events,
until `completed` or `failed`. A generation ID is the persisted user message ID
returned by the subscription. Replaying events does not restart inference.

Each conversation is an independent thread. Current model history is bounded
to 64 messages and 32 KiB, restricted to the actor, and reauthorized using stored
evidence. Legacy answers without provenance are excluded. Message revisions
remain immutable. Client disconnection is supported. Native execution checkpoints
and scoped conversation retrieval are described in
[Pengolo execution and memory](../../docs/src/architecture/pengolo_execution.md).
Transactional thread forks remain a separate capability.

Telemetry uses metadata-only OTLP traces, metrics and structured logs. Framework
payload/exception instrumentation is disabled to keep provider bodies, prompts,
tool results, credentials and signed URLs out of exported events.

## Verification

All tests run through Bazel. Unit and real PostgreSQL tests cover delegation,
tenant isolation, revoked history, ordered events, message revisions, admission,
native tool dispatch, MCP credential isolation and sandbox resource limits.
HTTP protocol tests exercise official Responses and compatible Chat Completions
tool loops in isolation, together and concurrently, including real Monty
calculations, effort forwarding, secret isolation and provider failure behavior.

The final stage of `//tests/e2e:pipeline_lifecycle_test` runs the real Gateway and
Scribe against the deterministic OpenAI protocol fixture. It compares chatbot
retrieval and causal statistics to the previously ingested PostgreSQL data,
tests ReBAC and Cedar ABAC, permits a root causal result with private inputs,
and verifies completion and replay after closing the WebSocket. The fixture
does not invent evidence; it combines real tool responses. This validates the
integration and security contracts, not a particular model's answer quality.

## Native document redaction

Pengolo can call `redact_document` for an authorized attachment, using bounded
RE2 rules, and return a downloadable redacted copy. There is no separate composer
redaction modal. The authenticated
`POST /pengolo/files/redact` endpoint forwards bounded PDF or UTF-8 text bytes
to Scribe's `POST /documents/redact`; the original is never added to a chat,
library, index or object store. The response is a local downloadable copy.
This path does not call a model, execute plugin code or grant storage authority.

Rules are declarative literals, built-in email/French telephone patterns or
RE2 expressions. Initials are a fixed transformation. There are at most sixteen
rules, 4,096 matches, 128 PDF pages and 16 MiB of decoded input/output. Linux
child processes have independent CPU, memory and wall-clock limits and receive
no provider credentials. Metrics record outcomes and counts, never content.

PDFium removes selected text objects and retains unselected glyphs at their
original origins; public initials are inserted without paragraph reflow.
PDF Oxide sanitizes metadata and garbage-collects the nonincremental output.
Verification checks removed glyphs, retained content and extracted private text.
Annotations and embedded files are removed. Images, forms, marked content,
thumbnails, layers and unsupported text geometry are refused. Matching private
text in a bookmark also refuses the operation rather than returning a partial
copy. Scanned documents require a separate supported preprocessing path.

Every output declares `requires_review: true` and
`coverage: provided_rules_only`. These results do not certify anonymization,
resolve ambiguous identities or enable privacy-required plugin execution.
A manual review is necessary before sharing the copy. Private source documents
must never be committed as test fixtures or uploaded to CI.

## Pseudonymized execution contexts

The protected document path requires an explicit platform binding for
`scientific/document.privacy`. In Studio, choose the scientific capability in
the platform profile and the isolated Scribe runtime. Register the verified
snapshot and bind its deployment. Follow the [Registry manifest contract](../../platform/registry/README.md).
Mount the snapshot volume read-only at `/var/lib/galadril/model-snapshots`.
Set `GALADRIL_MODEL_ARTIFACT_ROOT` to that exact path. Scribe rejects other
mounts and redirected directory components.
The historical directory setting has no authority in the service.

Only the isolated CPU child reads the original sources and invokes the
GLiNER detector. The detector receives no provider credential. Scribe checks
the entire snapshot before use, applies local rules for contact details and
abbreviations and requires a fresh release confirmation before returning
the projection. The confirmation contains one boolean. Detection remains
fallible and the projection requires review for sensitive use.

The project library keeps the authorized originals. Its search index contains
only the projected text, with source identifiers and PDF page numbers. Private
projects use full-text search without remote extraction, embeddings, or graph
enrichment. Chat tools return projected snippets and opaque file identifiers.
A PDF must contain readable text, and text files must be UTF-8. Each PDF is
bounded to 16 MiB, 128 pages and 65,536 extracted characters. PDF pages with
only images contribute no text. An unavailable detector or unreadable document
fails preprocessing without substituting the original.

Provision the model once as a deployment step. For the dashboard Compose stack,
run from the repository root:

```sh
uv run --no-project machine-learning/scribe/tools/install_private_model.py
```

Compose mounts that directory read-only and defaults to a 5 GiB Scribe memory
limit. Set `SCRIBE_PRIVATE_MODEL_HOST_DIR` to use a different host directory.
On Kubernetes, mount the same provisioned assets read-only in the Scribe
deployment overlay and set `SCRIBE_PRIVATE_MODEL_DIR` to the mount path.
One automatic projection runs at a time by default. An operator with sufficient
memory for two independent model copies can set
`SCRIBE_PRIVATE_PROJECTION_WORKERS=2` for the local detector. Broker-managed
requests each resolve their own tenant-bound plan, verify the snapshot and
obtain independent release confirmation. Excess managed requests are rejected
before resolution. Local requests without a broker may queue up to four total.
Each child loads local files with network downloads disabled and exits after
one payload. No projection cache or model state is shared between requests.

Document redaction is also available through the native `redact_document` chat
tool. It takes an explicitly attached file ID and up to sixteen declarative
matching rules. Gateway validates the generation and source, streams the
original into the bounded redaction service and publishes the resulting copy.
The model receives metadata and a download link. Automatic pseudonymization
for protected specialist attachments remains independent of these explicit
user-requested rules.

## Shared entity embedding profile

Vision and Gateway resolve the tenant's approved space before sending
content. Vision invokes Gateway's private model port within a GOL transfer
and checks its completion ID. The private Scribe compatibility route
`POST /pipeline/embed` accepts only pinned entity indexing and invokes the
same broker. Gateway calls
`POST /documents/embed` through the trusted document transport. Both send
`purpose` set to `entity`, one nonblank text (up to 16,384 characters) and
the `execution_id` of the selected role. Vision indexes with `query=false`.
Gateway searches with `query=true`. The two roles may have different
instructions or encoders. Both must produce 1,024 components for the entity
store. Pinned `document` requests use the same protocol with batches and
optional aligned images for indexing. Legacy unpinned document operations
retain their original response and cannot produce entity receipts.

The response contains finite unit vectors, the observed `encoder` and its
execution ID as `profile_id`. Consumers compare the complete receipt with
the approved role. The space ID also binds the other encoder, dimension and
metric. A missing, changed or unknown execution fails without a fallback.
Pinned requests bypass document memory and the shared native model retains
no inputs or vectors between calls. A standalone single-owner model can
explicitly enable a private cache, cleared on cleanup.

The workload proxy authenticates the calling service. The Python handlers
depend on that network boundary and must stay private. A GOL effect ID
correlates completion and limits duration. It does not authenticate the
caller or prove tenant authorization. Gateway document calls need no
effect headers. Tenant approval remains the responsibility of Gateway and
Vision, including revalidation before results are used.

For HippoRAG, `POST /documents/rank` requires the full approved
`embedding_profile` for `strategy=hipporag2`. The delegated plugin context
binds that profile to a separately model-authorized graph, checked before
embedding, before ranking and before returning references. Both paths use
the query and index roles independently, verify each execution, and close
their graph stores after the request. The shared server disables legacy
document memory. Private in-process consumers can opt in to legacy memory
with `DocumentRuntime(private_memory=True)`.

### Provisioning

Set `GALADRIL_MODEL_GATEWAY_URL` and `GALADRIL_MODEL_WORKLOAD_KEY_FILE`
on Scribe. Supply the distinct Scribe workload key through a read-only file
containing exactly 32 raw bytes without a line ending.
The trusted caller provides the authenticated tenant for each operation.
Scribe resolves `document.embedding`, `entity.embedding` and
`document.reranking` for that tenant before sending content. Registry
provides the pair of qualified encoder roles. The actor verifies local
artifacts and the broker owns all remote provider credentials. Unavailable
bindings and mismatched encoder receipts fail closed. Native retrieval model
loaders are packaged only for the benchmark fixtures.

For an asymmetric encoder pair, Scribe submits the original admission for
both roles and checks the effective encoder receipt against the selected
route. The admission UUID must be identical across the two roles.

A missing extraction binding produces a structured failure or an explicit
document warning. The source remains available for a later authorized retry.
Private pseudonymization runs before any model transfer. A provider key,
model cache or installed wheel cannot authorize a model call.

The alias accepts text completions. It cannot call tools, open attachments
or select reasoning controls. The [explicit text workflow](#explicit-registry-text-workflow)
schedules individual completions on the host. Scribe emits the complete
answer after verifying the execution receipt. Choose an output budget that
leaves room for input and system instructions within the deployment context.
The provider, endpoint and authentication remain outside this alias.

See the [Vision model execution guide](../../platform/vision/scientific_worker/README.md#registry-model-execution)
for local model provisioning, artifact checks and reindexing.
