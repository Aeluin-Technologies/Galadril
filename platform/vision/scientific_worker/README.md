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
for inference, Regex and Resolve is a `PipelineCommand` object with the
resumed GOL admission. Sink input has an additional private execution fence
from the Rust ledger.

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

Supported step kinds are built-in inference, fenced database sinks,
read-only Regex classification and read-only entity resolution with LI-ESKG
disabled. Set
`identity_resolution.enabled: false` in the operator's connector settings
for read-only Resolve. It ranks candidates using the existing signed evidence path. LI-ESKG needs a tenant-wide
allocation owner across revisions and writes an identity prototype in a
separate confirmation transaction. The native worker rejects LI-ESKG profiles
until that ownership and confirmation path are enforced.

Amarth remains on the existing Python Vision path. Its causal runner commits
edges individually and separately records successful, skipped and failed
runs in the causal cache. The native worker rejects a causal profile until
both write paths participate in its lease. Plugin step handlers and the
HippoRAG memory sink also retain their Python Vision entries. Scribe
classification retains its existing external-transfer path. Its GOL permit
lifetime and provider-call recovery need a native execution contract.
Vision owns successor selection and forwarding. The current monorepo lock does not specify a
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
