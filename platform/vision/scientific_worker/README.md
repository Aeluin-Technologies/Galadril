# Vision scientific workers

Vision starts the scientific child through a private stdin/stdout connection.
The child implements the version 1 execution contract, whose maximum UTF-8
frame length is 1 MiB. Rust chooses the worker generation, entrypoint,
resource reservation and lifetime. The worker runs one scientific step on a
serial event loop and returns its completion or structured failure. The
Gateway retains GOL authorization for the entire scientific effect. The worker
cannot publish to Kafka or advance the durable command.

## Provisioning

The operator mounts a JSON profile table and the existing Vision connector
settings. Profiles refer to immutable Registry publications. A worker fetches
the exact publication and binds the one requested step before accepting a
load. A command must carry the same tenant, execution identity, step ID and
type as the provisioned capability. The signed GOL admission in the command
must open the corresponding Gateway calculation.

```json
{
  "embedding-profile": {
    "tenant_id": "tenant_a",
    "pipeline_id": "document-pipeline",
    "revision_id": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
    "step_id": "embed"
  }
}
```

Set `start.profile` to the profile key and `execute.entrypoint` to the pinned
step ID. The load operation accepts the exact published model ID for inference
and the reserved `no-model` ID for other supported steps. The execute input
for inference, Regex and read-only Resolve is a `PipelineCommand` object
with the resumed GOL admission. Sink, causal and identity-enabled Resolve
use an envelope with a private execution fence from the Rust ledger.

Local and managed Ray accept optional top-level `trace_context` metadata
on both forms. The host injects W3C `traceparent` and `tracestate` from
the active consumer span. The worker extracts them into a fresh context
for one call, then restores its ambient context. Baggage, tenant identity,
authorization, receipt verification and execution fencing stay independent
of these headers. The carrier is removed before validating the business
input. Use matched worker and dispatcher builds for this private protocol.

```json
{
  "command": {
    "step": "persist",
    "step_type": "sink"
  },
  "execution_fence": {
    "lease_token": "00000000-0000-0000-0000-000000000001"
  }
}
```

The example omits the remaining required fields of `PipelineCommand`. The
worker derives the ledger scope from the validated command and provisioned
publication. The sink locks the active execution row inside the same tenant
transaction as the graph, vector and authorization outbox writes. It binds
the claim to the exact Gateway admission and commits an effect marker with
those writes. It retains the existing GOL write permits through commit.
A stale or mismatched claim fails before writing. The native sink starts
a 20-second budget before requesting the Gateway effect permit. PostgreSQL
17 and 18 use the remaining time to cap the transaction and lock wait while
retaining any stricter database limits. The budget leaves time for Gateway
to finish its 30-second permit.

The committed marker records the database result. The synthetic lost-response
test assumes Gateway still authorizes release and verifies replay without a
second write. A process crash between database commit and permit finish can
leave a marker while Gateway expires the unfinished calculation.
Gateway must authorize release again before Vision can publish that result.
An expired or unavailable calculation leaves release closed.

The worker returns one of these objects in the transport result.

```json
{"type":"completed","output":{"data":{}}}
{"type":"failed","failure":{"code":"access_denied","phase":"runtime_open","occurrence_id":"00000000-0000-0000-0000-000000000001"}}
```

A Regex profile pins a published `route` step with `routing: regex`.
It uses `no-model` and compiles the existing Python matcher once per worker,
preserving its grammar, capture groups, input limits and search timeout.
The successful output carries only a branch proposal and string or null
captures. Vision validates the proposed label against the immutable graph
and attaches the captures to the preserved command payload before releasing
authorized successors.

```json
{"type":"completed","output":{"branch":"legal","extractions":{"case_id":"REQ","section":null}}}
```

## Environments

- Build `//platform/vision/scientific_worker:local_worker` for the CPU Local
  environment. It uses no Ray libraries and includes the built-in text and
  embedding model modules. It uses the existing Eru, galadril-inference and
  Amarth Python and native dependencies. The local process sets CPU device
  defaults and hides CUDA before importing models. GPU and VRAM reservations
  return `unavailable`. Enforce physical resource limits in the deployment.
- Build `//platform/vision/scientific_worker:worker` for a Ray environment with
  inference model modules for text, embeddings, images, audio and OSINT.
  Pass `--mode managed` to launch a local Ray cluster or
  `--mode distributed --address <trusted-cluster-address>` to attach to a
  pre-provisioned cluster. The actor image must provide the same Python modules
  and mount connector settings and the GOL worker credential at the same
  trusted paths. Only profile identity and the path are supplied to its
  factory. The deployment controls which devices each actor can access.

Both launchers take `--profiles <json-path> --connectors <yaml-path>`. In a
source environment with the pinned Python dependencies, add
`platform/vision/scientific_worker` and `platform/vision/execution_adapter`
to `PYTHONPATH` and invoke `python -m galadril_scientific_worker`. The Local
Bazel binary accepts only `--mode local` and defaults to that mode.

## Lifecycle and coverage

One Local child reserves one worker generation. A successful destroy
acknowledges completion of native work and closes worker-owned model, database,
object store and GOL resources. Vision waits for process reaping before it
reuses physical capacity. If drain fails, callers can retry destroy or
observe the generation as unknown. Execute stays closed during drain. Unknown
IDs never prove termination.

Read-only Resolve ranks signed candidates with
`identity_resolution.enabled: false`. With LI-ESKG enabled, Resolve uses
an execution fence and confirms the candidate snapshot under the catalogue
lock. The transfer to `identity_compute` and a new prototype write to
`identity_state` have independent GOL checks. An existing prototype may only
contribute after its signed value and current read permission are checked.
A missing receipt on a new write is distinct from a missing receipt on
a stored candidate. The former still requires an authorized destination
that preserves the calculation's effective information flow.

The worker also dispatches causal steps through `CausalStep` and the
private memory sink through `MemorySink`. Approved plugin algorithms use
the separate execution service. Vision owns successor selection and forwarding. The current monorepo lock does not specify a
TensorFlow Vision runtime.

The worker test uses a deterministic PyTorch model with local fixture weights
and a Gateway transport fixture. It exercises the real inference engine,
warm reuse, scoped GOL binding, typed denial and cleanup. The local session
test covers closed-loop framing and failed drain recovery. The PostgreSQL
sink regression exercises a stale token, lease-row locking, cancellation
rollback and idempotent replay with both Rust-fenced and legacy writes.
Real CUDA, a live Registry/Gateway chain and distributed worker packaging
require separate validation.

```sh
bazel test --config=ci --config=ci-test --lockfile_mode=error \
  //platform/vision/scientific_worker:test_local_session \
  //platform/vision/scientific_worker:test_scientific_worker
```

## Registry model execution

A logical inference step declares a slot and capability in its published
pipeline. It uses the reserved `no-model` worker affinity because the Gateway
resolves the tenant's active binding on every invocation. Only the matching
source and approved transfer symbol may release a request. The worker verifies
the completion header and the execution receipt before returning a result.

```json
{
  "step": "index",
  "type": "inference",
  "input_from": ["source"],
  "ontology_required": true,
  "model_requirement": {"slot": "entity.embedding", "capability": "embedding"},
  "params": {"gol_transfer_symbol_key": "operations::Observation"}
}
```

To reindex, replay each authorized source through the same published graph
after activating the new encoder pair. Use a fresh command and admission for
each replay. Keep the original record identifier, timestamp and source grants.
The observation ID includes the target and space ID. A new vector space
creates a separate row. Retries with identical observations are idempotent.
A different observation under the same ID conflicts. Old spaces remain
independent and require their own authorization for searches. A reranker-only
change does not change the embedding space. The storage contract test
`//platform/vision/tests/postgres:test_eskg_contract_e2e` exercises this flow
against PostgreSQL with isolated model and permit transports.

### Operator configuration

Select the existing managed or distributed Ray scientific worker. In the
operator-owned `runtime.environment` of one driver, configure
`GALADRIL_MODEL_RAY_BIND` (for example `127.0.0.1:8409`),
`GALADRIL_MODEL_RAY_KEY_FILE` and `GALADRIL_MODEL_ARTIFACT_ROOT`. Mount the
listener key at exactly `/run/model-secrets/ray-key` and use that path for
the key setting. Use a canonical absolute snapshot path without symbolic
links, for example `/var/lib/galadril/model-snapshots`.
Use a read-only mount of the snapshots on every worker node. Restrict
ingress to Gateway using workload identity and mesh TLS or shared loopback.
The file contains the private Gateway-to-driver bearer key as exactly 32 raw
bytes without a line ending. Only the bearer on the wire is hexadecimal. The driver opens its private listener after Ray connects and
before reading its first command. Closing the parent releases its actors.

On scientific workers that run logical steps, configure
`GALADRIL_MODEL_GATEWAY_URL` and `GALADRIL_MODEL_WORKLOAD_KEY_FILE` with
the separate Vision identity. Distributed workers need the same settings
and mount on their nodes. Never put key contents or provider credentials
in a publication, process argument or Ray task. A namespace provides
routing only. Keep the Ray control plane private and authenticated.

Production launchers always require admission, even without any broker
settings. There is no environment or command-line switch for native model
loading. Only isolated E2E binaries link their own fixed qualification
bindings. A broker URL, workload key path, Ray listener address or listener
key path disables these bindings before serialization and on worker nodes,
even when the setting is empty.

Publish model inference with `model_requirement`, a GOL transfer symbol
and `ontology_required`. A historical `ProfiledEmbeddings` publication must
match the resolved `entity.embedding` space. The Eru extraction bridge
sends a single structured request to Scribe under the admitted tenant and
GOL transfer. It loads no local weights and requires terminal evidence plus
a tenant-bound generation receipt before releasing the graph. The fixed numerical kernels in statistics,
discovery and process accept partition calculations only. None of these
exceptions accepts an artifact path.

The broker rejects direct Whisper, SigLIP, GLM OCR, TimesFM and other
weight-backed selectors, including partitioned TimesFM. Migrate each to
a logical binding with compatible input and output contracts. There is no
automatic conversion of legacy payloads, local artifact paths or partition
plans to other model APIs. Test-only native fixtures use independent workers
without the broker settings.

The actor verifies every snapshot asset before loading local weights and
checks the file identities around each invocation. Only installed runtimes
are usable. The managed CPU path uses explicit actor placement and one
native call per actor. Concurrent requests for a busy actor receive a
capacity error. Actor instances belong to a tenant, immutable deployment,
profile revision and encoder role. A changed binding retires the previous
actor once idle. Under resource pressure the driver evicts idle actors in
order of least recent use. Every authenticated Gateway request must carry
one `x-galadril-model-deadline` header in Unix milliseconds. The driver
limits model execution to the remaining window and its own timeout,
retires actors after uncertain results and discards late outputs. Keep
Gateway and Vision clocks synchronized. Set `GALADRIL_MODEL_RAY_MAX_RESIDENTS` to cap the pool (default
two, bounded by the driver worker limit). Size the cluster to leave space
for the calling scientific worker and its separate model actor.

For multi-document indexing and reindexing, the driver converts an
authorized request of up to 32 documents into a Ray Data dataset. Only
document position, text and optional image bytes encoded as base64 enter
these blocks. No plan, credentials, tenant or actor handle enters the
dataset. Ordered Arrow batches contain up to eight documents. The driver
checks each row against the admitted request before invoking the same
leased model actor. Prefetching is disabled and each receipt is verified
before the next batch starts. A failed batch aborts the whole operation.
Query and single-document requests bypass dataset construction.

For generation, `llama-gguf` accepts a single
`model.gguf` with the fixed Qwen ChatML text format, CPU execution, 512 to
8192 context tokens, batch size one and no streaming or tools. The adapter
passes token IDs to llama.cpp and never evaluates a supplied chat template.

### Live qualification artifacts

`//platform/vision/scientific_worker:test_model_ray_live` is an explicit
network test. It stages the following public files in a temporary directory,
verifies their SHA-256 digests and runs repeated requests through Ray. No
weights are committed. The source cards for
[Qwen generation](https://huggingface.co/Qwen/Qwen3-0.6B-GGUF/tree/23749fefcc72300e3a2ad315e1317431b06b590a)
and [Qwen embeddings](https://huggingface.co/Qwen/Qwen3-Embedding-0.6B-GGUF/tree/370f27d7550e0def9b39c1f16d3fbaa13aa67728)
declare Apache-2.0, as does the tenant [Qwen replacement reranker](https://huggingface.co/ggml-org/Qwen3-Reranker-0.6B-Q8_0-GGUF/tree/a02f48bb4f057028298c21fa033da2b30d7742d5). The [ONNX conversion](https://huggingface.co/onnx-community/bge-reranker-v2-m3-ONNX/tree/6f5ff65298512715a1e669753bc754d2bc8f367b)
identifies [BAAI BGE reranker](https://huggingface.co/BAAI/bge-reranker-v2-m3/tree/953dc6f6f85a1b2dbfca4c34a2796e7dde08d41e)
as its Apache-2.0 base. The conversion declares no separate license.

| Runtime | File | SHA-256 |
| --- | --- | --- |
| llama-gguf | Qwen3-0.6B-Q8_0.gguf mapped to model.gguf | `9465e63a22add5354d9bb4b99e90117043c7124007664907259bd16d043bb031` |
| qwen3 | Qwen3-Embedding-0.6B-Q8_0.gguf | `06507c7b42688469c4e7298b0a1e16deff06caf291cf0a5b278c308249c3e439` |
| bge | onnx/model_quantized.onnx | `912fc1215c2dbff6499700534bd8d31253af01573861abbfc43afd1fab6cce5d` |
| bge | tokenizer.json | `8bf8afbfd11306bd872018c53bfdf2e160a56f8edbcf49933324404791c148d3` |
| qwen-reranker | qwen3-reranker-0.6b-q8_0.gguf | `22c9979ce4fbcdc5acdc310c6641c32797eff1aa980b8f7a2db8a8ea23429a48` |
