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
Ray additionally requires actor-specific stop evidence. After a bridge
disconnect, the controller retains uncertain reservations for the lifetime
of that controller. Durable recovery of orphan actors across controller
process loss still requires reconciliation.

The private adapter link uses versioned, bounded newline-delimited frames and
correlates each acknowledgement with the session's operation ID. The Local
worker receives only its explicit environment. In Managed mode a trusted
Python bridge owns the Ray driver. In Distributed mode the bridge connects to
a configured Ray cluster and holds actor handles for that session. Vision
owns lifecycle decisions in both modes. The Ray link currently serializes
operations within a driver session. Local worker reservations account for
logical resources and the scientific process environment owns any OS quota.
Ray's CPU, GPU and memory options are placement resources. Nonzero VRAM
requests are rejected by the current adapters.

## Service composition

`//platform/vision/rust:worker` takes the absolute path to one operator-owned
JSON configuration file. Set `role` to `ingress` or `worker`. Both roles
take `registry_endpoint`, `gateway_origin`, `gateway_key_file`, `brokers`
and `consumer_group`. The Gateway key stays on the trusted service mount.

Ingress also takes `schema_registry`, `schema_directory`,
`schema_capacity` and an optional `tenants` array. The packaged schema
directory contains the approved Avro schemas used by Intake. Ingress reloads
immutable Registry publications every five seconds and only updates its
Kafka subscription when topics change. A receipt authorizes every command
release. Kafka offsets advance after all required sends are acknowledged.

The worker uses `VISION_DATABASE_URL` from its environment. Provision the
execution-fence SQL migration with the existing schema provisioner. The
database role must enforce execution-row security. Set `database_connections`,
`lease_seconds` and `renew_seconds`. Renewals take place at or before half
the lease duration. Set `lane` to the broker resource class and configure
`publications` with the exact `tenant`, `pipeline`, `revision` and
`step` for each binding. Scientific bindings also declare an approved
`profile` and its `resources`. All replicas using one consumer group
load the same bindings. Independent binding sets use distinct groups
because each group acknowledges records outside its set.
Each resource vector contains `cpu_millis`, `memory_bytes`, `gpu_millis`
and `vram_bytes`. Admission requires live GOL authority before inspecting a
lease or replayed result. The worker opens a fresh release permit for each
confirmed Kafka send. The ledger stores the durable result before broker
release. Stable IDs let consumers correlate repeated deliveries after
partial publication. A fenced sink records its commit marker in the same
transaction as the graph, vector and outbox writes. Rust can recover the
outcome after a lost response while the original Gateway calculation and
its dependencies remain live. A Gateway restart or expired unfinished
permit can invalidate that calculation. The marker still fences repeat
writes and release remains denied until Gateway can restore the full
authorization history.

The `runtime` object declares `mode`, the absolute `program` path,
`args`, an explicit `environment` map, `capacity`, `tenant_capacity`,
`worker_limit`, `queue_capacity`, `idle_seconds`, `lifecycle_seconds` and
`execution_seconds`. Modes are `local`, `ray-managed` and `distributed`.
Use the Ray-free scientific launcher for Local mode. The Rust service passes
the runtime mode to the Ray bridge for Managed or Distributed operation.
Mount the worker's trusted profile bindings and connector settings separately
from the controller's database and Gateway credentials. See the scientific
worker and private Ray overlay guides for launcher and cluster configuration.

The Rust entry point is staged alongside the existing deployment. Only assign
commands to a controller when it supports every step assigned to that consumer.
The Rust bindings cover inference, native forwarding, filters and metadata routing,
trusted regex classification with Rust-validated successors,
built-in vector resolution with LI-ESKG disabled, and the fenced built-in
sink. Native bindings require no runtime process. The existing deployment
continues to serve the Python orchestration path pending parity, including
the scheduler, causal writes, LI-ESKG and plugin-specific runtime paths.

## Verification

The shared lifecycle tests cover scoped warm reuse, admission saturation,
logical cancellation, confirmed process or actor stop, and rejection of
malformed and uncorrelated replies. Application tests cover exact publication
identity, live Gateway checks before ledger access, effect-scoped Kafka
release and replay after send failure. PostgreSQL tests check expiry and
reassignment, stale-owner rejection, RLS visibility and durable results across
a pool restart.

See [runtime design references](vision_runtime_references.md),
[migration authorization invariants](vision_migration_invariants.md) and
[the benchmark protocol](vision_benchmark.md) for source evidence and the
scope of the measured results.
