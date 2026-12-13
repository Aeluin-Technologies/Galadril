# Galadril Scribe

Scribe runs PydanticAI agents behind Gateway's authenticated GraphQL API.
Inference is delegated to official OpenAI and/or administrator-configured vLLM servers;
Gateway owns conversations, generation events, attachments and authorization.
Scribe holds no database, SpiceDB or S3 credentials. The LaTeX report generator
and embedded mistralrs runtime have been removed.

## Running the service

Configure approved model aliases through environment variables or a deployment
secret store. vLLM is only required for aliases using that provider:

```sh
export SCRIBE_GATEWAY_TOOLS_URL='http://127.0.0.1:8082/internal/chat/tools'
export SCRIBE_MODELS='{"local":{"model":"<served-model-id>","base_url":"http://127.0.0.1:8000/v1"}}'
export SCRIBE_DEFAULT_MODEL='local'
bazel run //machine-learning/scribe/python/galadril_scribe:server
```

To combine local inference with official OpenAI, supply `SCRIBE_OPENAI_API_KEY`
from your secret store and configure both providers:

```sh
export SCRIBE_MODELS='{
  "local": {
    "provider": "vllm",
    "model": "<served-model-id>",
    "base_url": "http://127.0.0.1:8000/v1"
  },
  "cloud": {
    "provider": "openai",
    "model": "gpt-6.1-sol",
    "reasoning_efforts": ["low", "medium", "high", "xhigh", "max"],
    "default_reasoning_effort": "medium"
  }
}'
export SCRIBE_DEFAULT_MODEL='local'
```

With the shipped Compose stack, also set `SCRIBE_ENABLED=true` to enable
Gateway's chatbot adapter. Use `http://host.docker.internal:8000/v1` for a vLLM
server running on the Mac host; container loopback refers to the shared proxy
network, not the host. Compose forwards `SCRIBE_MODELS`, `SCRIBE_DEFAULT_MODEL`
and `SCRIBE_OPENAI_API_KEY` to Scribe. Kubernetes supplies them through the
existing `scribe-runtime` secret.

Each alias may override `api_key`; vLLM keys are separate from the shared OpenAI
key. Official OpenAI always uses `https://api.openai.com/v1/responses`, with
response storage disabled. vLLM uses the configured `/v1/chat/completions` API.
SDK environment variables such as `OPENAI_BASE_URL` cannot override these routes.
Existing aliases without `provider` remain compatible and default to `vllm`.

Remove all `vllm` aliases and select a cloud default for OpenAI-only operation.
Remove all `openai` aliases for local-only operation; no OpenAI key is required.
To run without inference, set `SCRIBE_MODELS='{}'` and unset
`SCRIBE_DEFAULT_MODEL` (or set it empty in Compose). The catalog is empty and
`POST /runs` returns 503. Neither absent provider is initialized or contacted.
Failures never switch providers automatically, preserving the selected data
destination. Set `SCRIBE_MAX_CONCURRENT_RUNS` to admit concurrent generations;
the default remains one across all providers.

The default listener is `127.0.0.1:8091`. Ambient deployments explicitly set
`SCRIBE_HOST=0.0.0.0` and `SCRIBE_PROXY_MODE=ambient`; the OCI target is
`//machine-learning/scribe/python/galadril_scribe:linux`. The service accepts
`POST /runs` and `GET /models` behind its workload proxy. Envoy admits the
Gateway's workload certificate. Frontends call Gateway.

Configure Gateway's `scribe.endpoint` as `http://127.0.0.1:8092`; its Envoy egress
listener establishes mTLS to Scribe. The reverse tool connection uses Scribe's
local egress port 8082 and the generation capability. See the
[proxy operation guide](../../docs/src/operations/proxies.md). Disable the optional chatbot
explicitly with `scribe.enabled: false` when no runtime is deployed.

On Apple Silicon, use the official [vLLM Metal plugin](https://docs.vllm.ai/projects/vllm-metal/en/stable/installation/)
in its own supported environment. On GPU servers, use vLLM's normal serving
deployment. Both share this HTTP adapter. An alternative OpenAI-compatible
server requires configuration only. Benchmark the selected model's peak memory,
prompt processing and generation throughput with PostgreSQL running before
setting concurrency; Scribe admits one generation at a time by default.

## Model discovery and selection

Private `GET /models` returns the configured default and approved aliases:

```json
{
  "default_model": "cloud",
  "models": [{
    "alias": "cloud",
    "provider": "openai",
    "model": "gpt-6.1-sol",
    "reasoning_efforts": ["low", "medium", "high", "xhigh", "max"],
    "default_reasoning_effort": "medium"
  }]
}
```

The catalog contains configuration, not a live provider health check or the
provider's unrestricted model inventory. Credentials and backend URLs are never
included. Only models supporting function calling should be configured.
Declare the efforts actually supported by each selected model; the values are
model-dependent, as described in the [official OpenAI reasoning guide](https://developers.openai.com/api/docs/guides/reasoning)
and [GPT-6.1 Sol model documentation](https://developers.openai.com/api/docs/models/gpt-6.1-sol).
For vLLM, enable the server's tool-call parser and, where required, its reasoning
parser. An empty `reasoning_efforts` list exposes no effort selection and sends
no reasoning parameter; an omitted default leaves the provider default intact.

Authenticated clients discover the same catalog through Gateway:

```graphql
query {
  scribeModels {
    defaultModel
    models { alias provider model reasoningEfforts defaultReasoningEffort }
  }
}
```

Choose an alias and optional effort on each turn:

```graphql
subscription {
  ask(conversationId: "<id>", prompt: "Find evidence and calculate the total",
      modelAlias: "cloud", reasoningEffort: "high") {
    content
  }
}
```

Gateway forwards the choices to Scribe as `model_alias` and `reasoning_effort`.
Scribe rejects unknown aliases and unsupported efforts with 422 before reserving
capacity or calling a provider. Omitting the effort uses the alias's configured
default. The effort controls inference only; hidden reasoning is neither
streamed nor persisted. Gateway retains the existing model alias on messages.

## Tools and data access

Every provider uses the same PydanticAI agent loop, native tools, sandbox limits,
MCP toolsets and authorization checks. The native loop runs typed `search`,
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
All 40 Scribe/plugin Bazel targets pass on BuildBuddy. A cold Licorne wheel build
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

A registered plugin can require a pseudonymized context. Scribe runs the pinned
GLiNER multilingual detector on CPU and applies local rules for contact details and
abbreviated names to supplied attachments when the corresponding specialist
team is active. Chat messages and answers follow the ordinary path. Without
the team, explicitly attached documents use the ordinary chat path. The chat
model can still see names missed by the detector. The isolated reviewer
retains its explicit attachment boundary.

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
Only one automatic projection runs at a time. The worker loads local files
with network downloads disabled.

Document redaction is also available through the native `redact_document` chat
tool. It takes an explicitly attached file ID and up to sixteen declarative
matching rules. Gateway validates the generation and source, streams the
original into the bounded redaction service and publishes the resulting copy.
The model receives metadata and a download link. Automatic pseudonymization
for protected specialist attachments remains independent of these explicit
user-requested rules.

## Shared entity embedding profile

Vision and Gateway resolve the tenant's approved space before sending
content. Vision calls `POST /pipeline/embed` with the GOL request ID and
deadline. The route admits only pinned entity indexing and returns the
correlated completion ID after inference. Gateway calls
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

Use a dedicated immutable model snapshot under
`$SCRIBE_DOCUMENT_MODEL_CACHE/qwen3-vl`. Scribe hashes the bytes of every
snapshot asset, including all weight shards, model and processor settings,
tokenizer and chat templates. The artifact digest is SHA-256 of a compact
UTF-8 JSON object mapping sorted relative POSIX paths to lowercase file
SHA-256 values. The adapter verifies file identities, sizes and timestamps
across loading and pinned inference. Changing any asset requires a new
approval and reindexing from authorized sources.

To derive a candidate in a trusted provisioning environment, load the pinned
model with the deployment's precision, dimensions and instruction. Inspect
the observation before approving it in Registry. For example, a symmetric
candidate uses the same encoder for each role.

```python
import os

from galadril_inference.models.embedding.qwen_vl import Qwen3VLEmbeddingModel
from galadril_pipeline.embedding_profiles import EmbeddingProfile
from galadril_scribe.retrieval_models import observed_encoder

model = Qwen3VLEmbeddingModel(
    compute_type="bf16", dimensions=1024, instruction="Represent the user's input."
)
model.load(os.environ["SCRIBE_DOCUMENT_MODEL_CACHE"] + "/qwen3-vl")
try:
    encoder = observed_encoder(model.observation)
    candidate = EmbeddingProfile.create(
        query=encoder, index=encoder, dimension=1024, metric="cosine"
    )
    print(candidate.model_dump_json())
finally:
    model.cleanup()
```

Set `SCRIBE_EMBEDDING_ENCODERS` on each replica to a JSON object with up to
eight entries keyed by the observed execution ID. Each value contains
`adapter` (`qwen3_vl`), `compute_type` (`bf16` or `int8`), `dimensions`
(64 through 2,048) and the exact `instruction`. For asymmetric retrieval,
measure both encoders and configure both entries. An empty map disables
pinned inference. The map only routes requests. It grants no tenant approval.
