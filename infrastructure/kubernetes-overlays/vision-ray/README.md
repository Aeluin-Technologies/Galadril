# Vision execution deployments

The current Vision Deployment and OCI image still start the Python service.
The configuration examples below stage native ingress, Local, Ray Managed,
and a controller that connects to an operator-managed External Ray cluster.
KubeRay deployment is deferred to a separate change.

## Runtime placement

| Mode | Vision process topology | Execution environment |
| --- | --- | --- |
| Local | The Rust controller starts and reaps a scientific child process with private stdin/stdout pipes. | A locked scientific environment for the selected profile. The Local process does not import or start Ray. |
| Ray Managed | The Rust controller starts a bridge child. The bridge starts a private local Ray runtime using the public API. | The bridge and actor processes have matching Ray, Python and approved scientific packages. Allow private temporary storage and size the shared-memory object store inside the container budget. |
| Distributed | The Rust controller starts a bridge child. The bridge connects to the private External Ray endpoint using Ray Client, and actors run on that cluster. | The bridge and compute images agree on Python 3.13 and Ray 2.59.0. Worker images contain the trusted worker package and the locked profile dependencies before startup. |

The initial transport uses inherited stdio, so the Rust controller and its
immediate child run in the same container. A separate sidecar needs an explicit
authenticated IPC transport and independently verified shutdown semantics.
Reserve stdout for worker protocol frames and send logs to stderr. Mount trusted
bootstrap connectors and profile bindings read-only. Published commands select
approved profile IDs. Deployment configuration supplies their actual handler and
dependency bindings.

## Controller OCI candidates

Build the appropriate image index from the locked Bazel configuration.

| Target | Contents |
| --- | --- |
| `//platform/vision/rust:ingress_images` | Native Vision ingress on the pinned C/C++ runtime base. |
| `//platform/vision/rust:local_images` | Native Vision and the Ray-free `local_worker` launcher on the pinned Python base. This launcher currently serves CPU profiles. |
| `//platform/vision/rust:ray_cpu_images` | Native Vision and the Ray launcher with the Local CPU text and embedding model bundle. Use for comparable CPU qualification. |
| `//platform/vision/rust:ray_images` | Native Vision and the scientific `worker` launcher for Ray Managed and Distributed. |

The CPU images keep Eru, GLM OCR, GOT OCR and the embedding sources. They
use the existing Linux CPU Torch and Torchvision locks and reuse the exact
GLiNER wheel with its remaining locked dependencies. The configured
`{local_cpu,ray_cpu}_dependencies_{amd64,arm64}_test` gates require the
CPU Torch wheel and reject stock Torch and CUDA packages. All four checks
passed with Bazel 9.3.0 and `--lockfile_mode=error`. The table compares
the stock Torch wheel sizes in `uv.lock` with the CPU wheels fetched during
that run. The figures exclude CUDA packages and do not measure image size.

| Linux architecture | Stock Torch wheel | CPU Torch wheel |
| --- | ---: | ---: |
| amd64 | 554,618,164 bytes | 196,253,851 bytes |
| arm64 | 453,999,200 bytes | 159,245,049 bytes |

Use the full Ray image for the other scientific model families and GPU
execution.

Each image starts `/usr/local/bin/worker` as UID and GID 1000 and passes
`/etc/galadril/vision.json` as its sole argument. Mount the JSON read-only.
Use the `ingress` role for the ingress image and the `worker` role for the
other two. The example worker configuration binds one immutable inference step.
Install its separate scientific profile JSON and connector YAML at the paths
supplied to the launcher. Keep DB connection credentials and Gateway keys in
their existing secret scopes.

Set `runtime.program` to `/app` in the worker images. Put the trusted launcher
arguments `--profiles /etc/galadril/profiles.json --connectors
/etc/galadril/connectors.yaml` in `runtime.args`. Rust appends the mode flag to
the Ray launcher. For Distributed, include the private Ray address using
`--address`. Define the child's explicit `runtime.environment` with
`PYTHONPATH=/site-packages`, a runtime `PATH`, the necessary connector settings
and a writable `HOME` and `TMPDIR`. The process supervisor clears the inherited
environment. Add bounded writable temporary storage and size `/dev/shm` for the
Ray Managed object store. Supply the managed Ray driver's token through a
mounted secret path with `RAY_AUTH_TOKEN_PATH` when using a read-only home.
Build targets assemble images only. Publication and switching workloads are
separate release actions.

## Staged controller

`controller.yaml` describes a candidate with zero replicas. It is outside the
normal kustomization and uses its own selector so its Pods cannot match the
existing Vision Deployment. Use distinct Deployment instance selectors for
ingress and worker roles. Select the corresponding digest-pinned controller
image and provide the files expected by its role.

| Topology | Controller configuration |
| --- | --- |
| Ingress | Start from `ingress.example.json` with the native ingress image. |
| Local | Start from `worker-local.example.json` with the Local image. |
| Ray Managed | Apply `worker-managed.patch.json` to the Local JSON and select the Ray CPU image for CPU qualification. The launcher owns the Ray head for this controller session. |
| External Ray | Apply `worker-external.patch.json` and select the Ray image. The controller disconnects from the external head at shutdown. |

Copy the configuration for the selected role into the Secret as `vision.json`.
For a worker, use `profiles.example.json` as the shape for `profiles.json`
and supply a site-specific `connectors.yaml`. For the two Ray modes, compose
the patch and the base with `jq -s '.[0] * .[1]'`. Replace the placeholder
tenant, pipeline, revision and step in the controller and profile documents as
a coordinated change. Install the same approved connector path on the
external Ray workers using the operator's secret mounts. Provision controller
database, Gateway and Ray client credentials separately. Provision
the Ray runtime journal schema from `platform/vision/rust/sql/ray_runtime_journal.sql`
for Ray Managed and External Ray in a dedicated database, using the
controller role to create the schema. Supply the direct PostgreSQL URL
through `vision-native-ray-journal`. The connection must stay on one
PostgreSQL session. Keep `runtime.journal_scope` stable across restarts of one
logical controller and distinct across independent controllers. Local uses
no Ray journal. Replace the external patch's placeholder endpoint with the
site's private Ray address and mount the matching client credentials.

The controller keeps each unresolved Ray generation in the resource budget
until it receives positive cessation evidence. A replacement head cannot
prove that an actor from another Ray session stopped. Preserve the journal
and investigate the previous session when a replacement remains quarantined.

Qualify on isolated topics and database state. Changing the consumer group
alone still allows both implementations to consume the same events. For a
cutover, ensure one implementation owns each topic and step and drain active
workers before replacing the workload.

## External Ray network

Provide a private Ray Client endpoint and matching token and TLS configuration.
Keep cluster administration and dashboard endpoints within the Ray trust domain.
Allow the controller to reach only the client endpoint and required service
connectors. Ray workers still enforce Vision's per-command authorization and
tenant-qualified model scopes.

Build each image architecture separately to keep the runtime dependency closure
within the available builder disk budget. On a host with a local container
engine, the explicit `{ingress,local,ray_cpu,ray}_load` targets load only the
matching architecture.

### Measured CPU OCI builds

BuildBuddy built both Linux amd64 images with Bazel 9.3.0 and
`--config=ci --config=release --config=ci-push --lockfile_mode=error`.
Each invocation checked out published revision
`ffe570391fd4347d4486e36fb5f8dde76ed6c85a` with the exact source patch to
`d8c5eb537758990265bfc7d38b8cdadf99aff972`.

| CPU image | Manifest SHA-256 | Layers | Compressed layer bytes | BuildBuddy |
| --- | --- | ---: | ---: | --- |
| Local amd64 | `a2a051abe5145b868dd56142d1cd2a387152c45ba6fd9b4b90168cadb50ab4e8` | 78 | 982,179,175 | [Invocation][local-amd64-build] |
| Ray amd64 | `73259dd5d188d5c5cc8cb485ac0b7bcb5626ceec59da7c52a2cab530bba76257` | 79 | 1,064,849,147 | [Invocation][ray-amd64-build] |

Each invocation produced the OCI index, manifest and layout metadata. A
separate retrieval verified the manifest SHA-256 against its index. The layer
totals sum the compressed blob sizes recorded in each manifest. These builds
provide Linux amd64 artifact evidence. The container and cluster runtime cases
are tracked separately.

BuildBuddy used the same locked Bazel configuration for Linux arm64 with the
exact patch to `2a4f1b8f1d1f45883be437702fe359266a635417` on
`ffe570391fd4347d4486e36fb5f8dde76ed6c85a`.

| CPU image | Manifest SHA-256 | Layers | Compressed layer bytes | BuildBuddy |
| --- | --- | ---: | ---: | --- |
| Local arm64 | `dc82edd8dffada031fdc7761f4fbdc55eda94f2c0e87cb2cde14cafcede570a9` | 78 | 849,786,458 | [Invocation][local-arm64-build] |
| Ray arm64 | `1f15c2a6a4de215dc9f899a64e4a7082dad3f17707cdc4bf1212e807bb7af756` | 79 | 931,265,351 | [Invocation][ray-arm64-build] |

Separate retrieval verified each arm64 manifest and configuration digest.
Both image configurations declare Linux arm64. The images were built from
different revisions on the two architectures, so the byte totals describe
those artifacts with their recorded provenance.

Qualify External Ray separately using the operator-managed cluster and the
actual controller and scientific images. Exercise authenticated startup,
interrupted execution and confirmed actor retirement. Repeat Local and Ray
Managed qualification with durable Kafka and PostgreSQL state across
controller restarts before switching the deployment.

[local-amd64-build]: https://app.buildbuddy.io/invocation/c97a4136-f13f-4c8f-84da-0a84020672ba
[ray-amd64-build]: https://app.buildbuddy.io/invocation/59b45584-519f-4b22-a86b-690828cd0510
[local-arm64-build]: https://app.buildbuddy.io/invocation/8507b869-c5a1-4e04-b3d9-a55d0e4d7b7e
[ray-arm64-build]: https://app.buildbuddy.io/invocation/66096a35-b1d5-45c9-95b1-b6164da32f7a
