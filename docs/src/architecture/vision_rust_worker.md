# Vision Rust service

The Rust Vision service owns publication admission, resource reservations,
worker provisioning, execution leases and broker release. The reusable
`vision-orchestration` crate contains the worker lifecycle and execution
protocol. The Galadril service binds that crate to Registry, Gateway GOL,
Kafka and the tenant-scoped PostgreSQL execution ledger.

## Execution

```mermaid
flowchart LR
    I["Intake Avro"] --> K["Kafka raw topic"]
    K --> V["Rust Vision ingress"]
    V --> R["Registry publication"]
    V --> G["Gateway GOL"]
    V --> C["Kafka command lane"]
    C --> W["Rust Vision command worker"]
    W --> G
    W --> P["PostgreSQL execution ledger"]
    W --> S["Local worker or Ray Core"]
    W --> O["Result and successor topics"]
```

A worker generation has a controller-issued UUID. Its reservation covers
startup, model loading, execution and destruction. The affinity includes the
tenant, immutable route, runtime profile and model. Cancelling a caller leaves
the reservation in place until the backend operation settles. Idle workers
drain after the configured timeout. The local adapter joins its direct child.
Ray additionally requires actor-specific stop evidence. The PostgreSQL
runtime journal keeps each uncertain reservation across controller restarts.
The replacement reconciles against the original cluster session, actor and
creation nonce before releasing capacity. A replacement cluster session
without positive cessation evidence leaves the old reservation quarantined.

The private adapter link uses versioned, bounded newline-delimited frames and
correlates each acknowledgement with the session's operation ID. The Local
worker receives only its explicit environment. In Managed mode a trusted
Python bridge owns the Ray driver. In Distributed mode the bridge connects to
a configured Ray cluster and holds actor handles for that session. Vision
owns lifecycle decisions in both modes. The driver serializes control
exchanges on one link. When configured for several workers, independent
Ray actors can execute concurrently while each generation remains
single-flight. Local worker reservations account for logical resources and
the scientific process environment owns any OS quota.
Ray's CPU, GPU and memory options are placement resources. Nonzero VRAM
requests are rejected by the current adapters.

## Service composition

`//platform/vision/rust:worker` takes the absolute path to one operator-owned
JSON configuration file. Set `role` to `ingress` or `worker`. Both roles
take `registry_endpoint`, `gateway_origin`, `gateway_key_file`, `brokers`
and `consumer_group`. The Gateway key stays on the trusted service mount.

Ingress also takes `schema_registry`, `schema_directory`,
`schema_capacity` and an optional `tenants` array. The packaged schema
directory contains the approved Avro schemas used by Intake. Mount custom
record schemas directly in that directory. A published source can bind
`finance.avsc` or `schemas/avro/finance.avsc` to the mounted file. Ingress
reloads immutable Registry publications every five seconds and only updates its
Kafka subscription when topics change. A receipt authorizes every command
release. Kafka offsets advance after all required sends are acknowledged.

For scheduled causal steps and [discovery scans](../../../platform/vision/automatic-discovery.md), an ingress may configure `causal_schedule`
with `proofs_path`, `raw_bucket`, an exclusive UTC `after` watermark and
`replay_seconds`. Keep the credentials file on a trusted read-only mount.
Each preissued Gateway proof must bind one tenant, publication revision,
block, target, occurrence instant, exact source and deterministic command ID.
Gateway rechecks the signed handoff, the live actor and the source before
publication. Restart ingress after updating the proof file. A missing proof
skips the occurrence for that run. This mode requires an existing authorized
issuer for the handoff. The scheduler has no authority to issue a delegation.

An ingress can set `attest_native_inputs` for source-issued forwarding, filter
and metadata routes. Provision a separate 32-byte issuer key at
`/run/gol-handoff-secrets/issuer-key` in Gateway and ingress. Set
`GOL_HANDOFF_AUTHORITY_KEY_PATH` in Gateway to that exact path. Neither the
command worker nor a scientific child receives this key. Gateway authenticates
the ingress and signs the versioned digest of the immutable recipient input.
The digest covers the event and publication coordinates, payload and attributes.
Transport headers, admission tokens and retry counters can change during delivery.

The worker uses `VISION_DATABASE_URL` from its environment. Provision the
execution-fence SQL migration with the existing schema provisioner before
starting an upgraded worker. The migration adds the nullable input-evidence and
authorization columns for attested results. The database role must enforce
execution-row security. Set `database_connections`,
`lease_seconds` and `renew_seconds`. Renewals take place at or before half
the lease duration. `command_concurrency` sets the combined bound on queued
and active commands, from 1 to 64. The default is 1. Partitions progress
independently, and each partition acknowledges a delivery before starting
the next. A rebalance invalidates offset acknowledgements for the previous
assignment. Set `lane` to the broker resource class and configure
`publications` with the exact `tenant`, `pipeline`, `revision` and
`step` for each binding. Scientific bindings also declare an approved
`profile` and its `resources`. All replicas using one consumer group
load the same bindings. Independent binding sets use distinct groups
because each group acknowledges records outside its set.
Each scientific profile is pinned to one tenant, revision and step. Give
separate routes separate profiles. Each resource vector contains
`cpu_millis`, `memory_bytes`, `gpu_millis` and `vram_bytes`. Admission requires live GOL authority before inspecting a
lease or replayed result. The worker opens a fresh release permit for each
confirmed Kafka send. The ledger stores the durable result before broker
release. Stable IDs let consumers correlate repeated deliveries after
partial publication. A fenced sink records its commit marker in the same
transaction as the graph, vector and outbox writes. Vision persists the
exact result with a Gateway-signed stage checkpoint. After a Gateway
restart, the checkpoint can restore scoped broker release after Gateway
rechecks the live actor and the exact durable bytes. A database effect
committed before issuance of this checkpoint still needs the original
admission and confirmed effects. If that authorization is lost, the marker
fences repeat writes and release remains denied.

For an attested native input, Gateway rechecks its signed digest before ledger
access. It signs the accumulated authorization context after confirmation of the
protected `running` transfer. The ledger stages that receipt and the exact
result together under the active execution fence. On retry, Vision recomputes
the pure native output and verifies it against the staged result. Gateway
rechecks the actor, source, publication and retained dependencies before it
seals the stored result for broker release.

This recovery applies to forwarding, filters and metadata routes issued from
attested ingress records. Recovery requires the Gateway confirmation in the
staged candidate. An unconfirmed transfer retains its original hold.

After Kafka confirms the protected write, the worker can retry a lost Gateway
completion reply once. The same live owner retains the exact signed receipt for
60 seconds after settlement. Staging still requires the active PostgreSQL fence.

The `runtime` object declares `mode`, the absolute `program` path,
`args`, an explicit `environment` map, `capacity`, `tenant_capacity`,
`worker_limit`, `queue_capacity`, `idle_seconds`, `lifecycle_seconds` and
`execution_seconds`. Modes are `local`, `ray-managed` and `distributed`.
Use the Ray-free scientific launcher for Local mode. The Rust service passes
the runtime mode to the Ray bridge for Managed or Distributed operation.
Mount the worker's trusted profile bindings and connector settings separately
from the controller's database and Gateway credentials. See the scientific
worker and private Ray overlay guides for launcher and cluster configuration.

### Isolated Local plugin workers

A dedicated CPU worker may bind a published algorithm to an operator-approved
native plugin artifact. Registry pins the capability ID, version, OCI manifest
SHA-256 and data projection. The worker configuration binds the same digest and
includes the absolute OCI layout in `publications[].plugin_artifact.oci_layout`.
It also supplies the normal `profile` and `resources` fields for that binding.

Select `runtime.mode: "local"` and install the approved launcher at
`/usr/local/bin/isolated-plugin`. Plugin worker configurations require empty
`args` and `environment` settings. Vision builds launcher arguments from the
operator's profile and the exact Registry definition. Scientific profiles use a
separate worker process. Approved OCI layout files and launcher installation are
operator-controlled. The launcher must check the manifest and executable, apply
kernel restrictions before plugin code, and replace its own process with the
verified executable. The Local supervisor then tracks and reaps that process
directly.

The worker receives the single projected application value, published parameters
and capability identity. A successful proposal is stored under the published
key in `algorithm_results` while the host preserves the original record and
continues to own authorization, routing, and effects. The native launcher
profile admits statically linked executables. Python plugin execution and
existing business pipeline adaptations require their own qualification.

The Rust entry point is staged alongside the existing deployment. Only assign
commands to a controller when it supports every step assigned to that consumer.
The Rust bindings cover inference, native forwarding, filters and metadata routing,
regex and SLM classification with Rust-validated successors, the isolated
algorithm port, the fenced built-in sink,
HippoRAG2 indexing, built-in vector resolution and causal execution. Causal
work journals the result with its exact effects and verifies scheduled command
identity and authority before consulting the execution ledger. The transaction
fits up to 63 causal links and one cache write in the current GOL permit.
Fenced Scribe calls require
a correlated terminal response. Losing the response withholds Gateway effect
completion. Scribe retains its native work reservation until settlement. Built-in `resolve` uses fenced LI-ESKG
by default and checks the database contract before subscribing. Specify
`resolution_mode: "read-only"` for a profile whose trusted scientific
connector disables identity effects. Native bindings require no runtime
process. The existing Python deployment continues to serve active pipelines
while the remaining causal and plugin paths and the integrated topologies
are qualified.

## Unattended causal scheduling

The legacy Python timer chooses an occurrence from the published cron and
emits its time and target. The production publication gate requires an exact
tenant source object. The timer supplies neither that source nor a Gateway
admission, so the gate denies before opening a calculation or writing to Kafka.
The timer's permit fixture tests successful dispatch under supplied authority.
The production-gate case in `//platform/vision/tests/streaming:test_streaming_timer`
checks that this authority is absent from the legacy timer.

Gateway creates an input calculation during authenticated upload finalization.
That path pins the actor, staged object revision and server-classified channel.
The native input attestation likewise requires the isolated ingress workload
and an original input calculation. The resume and checkpoint APIs consume
proof of earlier authority. An unattended timer needs its own explicit
delegation contract with the following properties.

- An authenticated source owner opts into a bounded schedule. Gateway records
  the actor and issuer, tenant, finalized object key and immutable version,
  active pipeline revision and causal block, selected targets, activation
  interval and revocation state. The grant remains under Gateway ownership.
- Vision requests one occurrence by delegation identity, approved target and
  claimed UTC instant. Gateway authenticates the scheduler workload,
  re-evaluates the exact published cron and derives the existing command ID
  from the approved coordinates. Gateway rejects a changed revision, early
  execution and occurrences outside the grant or replay window.
- At issuance Gateway rechecks live actor status, source ownership and
  finalized revision, source and target access, pipeline execution permission,
  ontology binding and the GOL transfer policy. Gateway signs the exact
  block, command and source in the handoff. The signed evidence binds the
  grant so subsequent verification checks its expiry and revocation.
- Repeating an authorized occurrence preserves its command identity and the
  same input scope. Gateway can recover an interrupted issuance without
  extending the grant. Vision publishes behind the existing live transfer
  permit and keeps the normal bounded replay and execution-claim rules.

The issuer's service-level acceptance tests must cover these cases.

| Case | Expected result |
| --- | --- |
| Correct actor, finalized source, active causal block, approved target and occurrence within the window | A command-specific handoff verifies through the normal worker path. The durable run and its result remain bound to the approved occurrence. |
| Worker credential or publication alone, generic lineage, another actor, tenant, source revision, target, block or publication revision | Denial before issuance, broker send or ledger lookup. |
| Expired or revoked grant, removed actor, changed source or revoked live permission | Refuse a new handoff and deny protected use of an earlier scheduled handoff after revalidation. |
| Wrong cron instant, early request, changed command coordinates or retry outside the allowed replay window | Refuse issuance and leave the broker unchanged. |
| Lost issuer response, repeat delivery or concurrent requests for the same occurrence | Preserve one logical command and effect scope. Recovery preserves the original authority boundary. |

## Authorization outbox relay

PostgreSQL sink transactions also enqueue the relationship changes required by
SpiceDB. Run the standalone authorization relay alongside native Vision. The
relay uses the existing versioned leases, retries and idempotent SpiceDB writes.

Start the relay after the existing database provisioner has initialized the
outbox schema. Pass the operator-owned connector configuration to `--config`.
Give the relay only the PostgreSQL maintenance credential, the SpiceDB writer
credential and any broker access its configured dead-letter topic requires.
Supply these credentials outside the worker configuration. The relay validates
its maintenance privileges before opening the broker connection.

Build the standalone Linux image with
`//platform/vision/src/galadril_vision/connectors/authz:relay_amd64` or
`//platform/vision/src/galadril_vision/connectors/authz:relay_arm64`.

## Plugin execution boundary

Plugins supply their transformations, algorithms, blocks, ontologies, schemas
and tools through the deployment catalogue. Registry must bind each executable
capability to its approved version and artifact in an immutable pipeline
revision. The runtime verifies the executable artifact against that binding
before it runs. The publication digest identifies the pipeline definition.
The artifact digest identifies the executable selected by the operator.

Vision remains the authority for orchestration, admission and the command
envelope. A plugin receives only the data and parameters projected by the
approved binding. Vision validates the proposed output against the published
schema and retains control of command identity, routing, authorization and
effect settlement. A manifest can describe capability requirements. Live
authorization comes from the host's GOL, Cedar and SpiceDB checks. Run plugin
code across an isolation boundary that withholds infrastructure credentials
and arbitrary access to storage or network services. Retire a reserved worker
after positive proof of termination.

The document transfer boundary follows the same contract. A plugin interprets
its source schema and proposes a secondary object. Gateway independently
binds that reference to the admitted trigger, immutable object versions, tenant,
byte digest and live authorization. The host chooses the authorized operation
and destination and issues a single-use, time-bounded grant. Scribe verifies
the bounded bytes and digest before parsing and returns terminal proof for the
exact request. Mail's index, message structure and thread semantics belong to
its plugin. The existing Mail-specific receiver is a residual path to replace
before enabling the generic binding.

## Verification

The shared lifecycle tests cover scoped warm reuse, admission saturation,
logical cancellation, confirmed process or actor stop, and rejection of
malformed and uncorrelated replies. Application tests cover exact publication
identity, live Gateway checks before ledger access, effect-scoped Kafka
release and replay after send failure. PostgreSQL tests check expiry and
reassignment, stale-owner rejection, RLS visibility and durable results across
a pool restart. The two Linux CPU Ray qualification targets produce reproducible
Bazel coverage receipts. Their outer Python test processes are instrumented.
The Managed bridge subprocess and Ray Data task still lack worker-body samples.
[Verified Linux Ray coverage](https://app.buildbuddy.io/invocation/dee3912f-ecb4-4325-92f6-e0396ce0ddba)

See [runtime design references](vision_runtime_references.md),
[migration authorization invariants](vision_migration_invariants.md) and
[the benchmark protocol](vision_benchmark.md) for source evidence and the
scope of the measured results.
