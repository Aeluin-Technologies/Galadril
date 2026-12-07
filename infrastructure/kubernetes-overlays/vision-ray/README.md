# Vision execution deployments

The current Vision Deployment and OCI image still start the Python service.
This overlay renders the namespace and policies for the candidate distributed
deployment. The suspended `ray-cluster.yaml` template is rendered separately with
site-specific image digests, credentials and network routes.

## Runtime placement

| Mode | Vision process topology | Execution environment |
| --- | --- | --- |
| Local | The Rust controller starts and reaps a scientific child process with private stdin/stdout pipes. | A locked scientific environment for the selected profile. The Local process does not import or start Ray. |
| Ray Managed | The Rust controller starts a bridge child. The bridge starts a private local Ray runtime using the public API. | The bridge and actor processes have matching Ray, Python and approved scientific packages. Allow private temporary storage and size the shared-memory object store inside the container budget. |
| Distributed | The Rust controller starts a bridge child. The bridge connects to the private KubeRay head using Ray Client, and actor compute runs on dedicated worker Pods. | The bridge and compute images agree on Python 3.13 and Ray 2.59.0. Worker images contain the trusted worker package and the locked profile dependencies before startup. |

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
| KubeRay | Use the External Ray controller settings together with the separate `ray-cluster.yaml` and network overlay. The cluster controller owns the head and the autoscaler owns worker Pod counts. |

Copy the configuration for the selected role into the Secret as `vision.json`.
For a worker, use `profiles.example.json` as the shape for `profiles.json`
and supply a site-specific `connectors.yaml`. For the two Ray modes, compose
the patch and the base with `jq -s '.[0] * .[1]'`. Replace the placeholder
tenant, pipeline, revision and step in the controller and profile documents as
a coordinated change. Install the same approved connector path on the
distributed worker Pods through the `vision-ray-science` Secret. Provision
controller database, Gateway and Ray client credentials separately. Provision
the Ray runtime journal schema from `platform/vision/rust/sql/ray_runtime_journal.sql`
for Ray Managed and External Ray in a dedicated database, using the
controller role to create the schema. Supply the direct PostgreSQL URL
through `vision-native-ray-journal`. The connection must stay on one
PostgreSQL session. Keep `runtime.journal_scope` stable across restarts of one
logical controller and distinct across independent controllers. Local uses
no Ray journal. Use the external patch's certificate paths for both a KubeRay
cluster and a separately managed Ray cluster, with the site's private address
in the latter case.

The controller keeps each unresolved Ray generation in the resource budget
until it receives positive cessation evidence. A replacement head cannot
prove that an actor from another Ray session stopped. Preserve the journal
and investigate the previous session when a replacement remains quarantined.

Qualify on isolated topics and database state. Changing the consumer group
alone still allows both implementations to consume the same events. For a
cutover, ensure one implementation owns each topic and step and drain active
workers before replacing the workload.

## Distributed network

The candidate operator pin is KubeRay `1.7.2`, paired with Ray `2.59.0` from
`uv.lock`. The `ray-cluster.yaml` template defines the CPU `RayCluster`
named `vision` in the `vision-ray` namespace. Replace each placeholder image
with the digest of a Ray node image that includes the approved scientific
package and Ray CLI. KubeRay launch and health commands need a compatible
shell and tooling in that image. Install dependencies before startup. The
controller image targets above package the bridge and its scientific closure.
The checked-in policies use KubeRay's generated pod labels. The controller should
carry `app.kubernetes.io/name=vision-native` and
`app.kubernetes.io/component=controller` in namespace `galadril`. It connects to
`ray://vision-head-svc.vision-ray.svc.cluster.local:10001` on an internal
`ClusterIP`. Adapt the domain if the cluster uses a different DNS suffix.
Restrict workload and pod-label administration in these namespaces. The policies
require enforcement by the installed CNI and combine additively with other
policies selecting the same pods. [KubeRay release][kuberay-release],
[KubeRay labels][kuberay-labels], [Kubernetes NetworkPolicy][network-policy].

Ray peers can connect inside the dedicated cluster and resolve DNS. The head
accepts controller traffic only on the Ray Client port. Keep the dashboard,
Jobs API, Serve and GCS off external proxies and ingress. Vision's side of the
connection needs matching egress authorization if the controller namespace
applies egress restrictions. Native Ray does not use this one-port arrangement
and needs separately verified connectivity and identities. [RayCluster
configuration][ray-config], [Ray Client][ray-client].

The template uses `authOptions.mode: token` with a site-provisioned
`vision-ray-token` Secret and enables `tlsOptions`. Automated Ray-node
certificate provisioning requires cert-manager and the alpha
`RayClusterMTLS` feature gate in KubeRay 1.7.2. Verify certificates cover the
accepting service and pod addresses. Provision a separate client certificate
and mount its key, certificate, cluster CA and token file read-only for the
controller's bridge. Set `RAY_USE_TLS=1`, `RAY_TLS_SERVER_CERT`,
`RAY_TLS_SERVER_KEY`, `RAY_TLS_CA_CERT`, `RAY_AUTH_MODE=token` and
`RAY_AUTH_TOKEN_PATH` in the bridge's explicit environment. Enable compute only
once credential and network policy requirements are verified.
[Ray token authentication][ray-auth], [Ray Client TLS wiring][ray-client-tls],
[Ray TLS guides][ray-tls], [KubeRay mTLS status][kuberay-mtls].

The template disables automatic API-token mounts. The autoscaler alone mounts
a projected token for the head's ServiceAccount. Add site-specific head egress
to the Kubernetes API and verify the operator-created namespace-scoped RBAC. Add narrowly scoped connector egress for individual
worker roles once their runtime needs and workload identities are known.
The current Istio policy permits the existing Vision identity to contact
Gateway and Scribe. Per-worker access must preserve those workload boundaries
as well as the per-command authorization rules. A Ray cluster is one trusted
compute domain. Treat its network policy and TLS as workload-level controls
while maintaining GOL scope, RLS and tenant-qualified model state at the
application boundary.

## RayCluster and bounded Ray jobs

Use the persistent `RayCluster` for Vision's continuous broker consumers.
Eviction and actor drain let the compute pool return to zero worker Pods while
keeping one head available for subsequent work. An external head remains under
its owner's control even after the bridge disconnects.

KubeRay `RayJob` can provision a temporary cluster for a finite program and
clean it up after terminal success or failure with `shutdownAfterJobFinishes`
and `ttlSecondsAfterFinished`. Its startup and execution deadlines can bound
cluster lifetime. Vision's current worker remains in its broker consume loop
until shutdown, so it requires a finite batch entrypoint before RayJob can own
the lifetime of a Vision workload. That entrypoint must drain scientific work
and persist the terminal batch outcome before cluster deletion. A bounded-job
qualification must observe success and failure, durable results after cluster
deletion, expiry cleanup and lease fencing after an interrupted job.
[KubeRay 1.7.2 RayJob spec][kuberay-rayjob], [Ray 2.59 RayJob guide][ray-rayjob].

## Capacity and validation

Set zero schedulable CPU and GPU capacity on the head and keep its Pod running
for the cluster lifetime. Start worker groups at zero replicas where the first
workload tolerates provision time. Set finite per-group maxima, request and
limit resources against measured profiles, and include object-store memory and
temporary storage in worker sizing. Kubernetes CPU and RAM limits bound the
pod. Ray's resource requests guide placement. GPU allocation comes from the
device plugin, and physical VRAM isolation requires a validated device partition
or an exclusive device. [KubeRay autoscaling][ray-autoscaling],
[Ray logical resources][ray-resources].

Idle scale-down depends on Vision draining and destroying actors and releasing
Ray object references. Ray Client reconnect behavior and a lost worker lease
are separate from proof that scientific code stopped. Retain the reservation
through fenced reconciliation instead of admitting replacement work against
unverified capacity. Record cold start, head and bridge resource floor, worker
scale-out and scale-in, and resource release after actor termination.

Offline rendering and the deployment contract test exercise the isolation
configuration. The CPU template also passed validation against the KubeRay
1.7.2 `ray.io/v1` CRD schema. The schema file SHA-256 was
`c44704442eef0c6721ad40c1d66782c8bd3fdab9d3344306a5820910a679baa1`.
An offline render at `fd782cc6cef9643c76c3950ea4ba3fae302ac629`
also validated the candidate Deployment, Namespace and three NetworkPolicies
against the Kubernetes v1.33.9 OpenAPI schema. The 13 deployment and simulated
cluster-lifecycle cases passed. The local Docker socket was unavailable, so
the isolated k3d fixture could not exercise the controller, operator, or
network runtime. [KubeRay CRD][kuberay-crd], [Kubernetes OpenAPI][kubernetes-openapi].

A separate disposable BuildBuddy run used the published source revision
`0b68be24353fa22c9bcf2107ea5ced5cd6e923b1`. Its Linux 5.15 Firecracker guest
provided cgroup v2 and 12.3 GiB of RAM. Docker recorded exit code 1 and
`OOMKilled=false` for K3s v1.37.1. The kubelet reported that
`/proc/sys/kernel/keys/root_maxkeys` and `root_maxbytes` were missing when
starting its container manager. The job removed the container before Helm
installation. [BuildBuddy invocation][kuberay-bootstrap], [Kubelet source][kubelet-kernel-tunables].

Run the live qualification on a disposable Linux runner that exposes both
kernel keyring sysctls and supports the node's cgroup and CNI requirements.
Verify the API readiness endpoint and a schedulable Ready node before
installing KubeRay. BuildBuddy's published Linux 5.15 guest configuration
disables `CONFIG_KEYS`. Its published Linux 6.18 configuration enables it.
Verify the kernel and sysctls on the assigned worker before using that runner
for qualification. [BuildBuddy kernel support][buildbuddy-kernel-support],
[Linux 5.15 config][buildbuddy-kernel-5-15], [Linux 6.18 config][buildbuddy-kernel-6-18].

These commands validate configuration without starting a cluster. The
previous combined OCI invocation exhausted the BuildBuddy command runner's
disk while fetching the Linux arm64 Torch and CUDA closure. Build
`ingress_amd64`, `local_amd64`, `ray_cpu_amd64` and `ray_amd64` separately from their arm64
counterparts to attribute failures and avoid fetching both dependency sets
into one worker. On a host with a local container engine, the explicit
`{ingress,local,ray_cpu,ray}_load` targets load only the matching architecture.

```sh
kubectl kustomize infrastructure/kubernetes-overlays/vision-ray
bazel test --config=ci --lockfile_mode=error //infrastructure/docker/tests:test_vision_runtime_deployment
bazel test --config=ci --lockfile_mode=error //platform/vision/rust:ingress_multiarch_index_test //platform/vision/rust:local_multiarch_index_test //platform/vision/rust:ray_multiarch_index_test
```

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

Distributed activation still requires an end-to-end KubeRay run with the actual
controller and scientific images. Exercise controller access, blocked access
from unrelated pods, denied untrusted credentials, authenticated actor startup,
interrupted execution, worker drain and return to zero worker replicas. Run
CPU and GPU profiles separately on compatible nodes. Repeat the Local and Ray
Managed tests with durable Kafka and PostgreSQL state across controller
restarts. Use the resulting parity evidence before switching the existing
deployment.

[kuberay-release]: https://github.com/kuberay-project/kuberay/releases/tag/v1.7.2
[kuberay-labels]: https://github.com/kuberay-project/kuberay/blob/v1.7.2/ray-operator/controllers/ray/utils/constant.go#L17-L19
[network-policy]: https://kubernetes.io/docs/concepts/services-networking/network-policies/
[ray-config]: https://github.com/ray-project/ray/blob/ray-2.59.0/doc/source/cluster/kubernetes/user-guides/config.md
[ray-client]: https://github.com/ray-project/ray/blob/ray-2.59.0/doc/source/cluster/running-applications/job-submission/ray-client.rst
[ray-auth]: https://github.com/ray-project/ray/blob/ray-2.59.0/doc/source/cluster/kubernetes/user-guides/kuberay-auth.md
[ray-client-tls]: https://github.com/ray-project/ray/blob/ray-2.59.0/python/ray/util/client/worker.py#L170-L173
[ray-tls]: https://github.com/ray-project/ray/blob/ray-2.59.0/doc/source/cluster/kubernetes/user-guides/tls.md
[kuberay-mtls]: https://github.com/kuberay-project/kuberay/releases/tag/v1.7.0
[ray-autoscaling]: https://github.com/ray-project/ray/blob/ray-2.59.0/doc/source/cluster/kubernetes/user-guides/configuring-autoscaling.md
[ray-resources]: https://github.com/ray-project/ray/blob/ray-2.59.0/doc/source/ray-core/scheduling/resources.rst
[kuberay-rayjob]: https://github.com/kuberay-project/kuberay/blob/v1.7.2/ray-operator/apis/ray/v1/rayjob_types.go
[ray-rayjob]: https://github.com/ray-project/ray/blob/ray-2.59.0/doc/source/cluster/kubernetes/getting-started/rayjob-quick-start.md
[kuberay-crd]: https://github.com/kuberay-project/kuberay/blob/v1.7.2/ray-operator/config/crd/bases/ray.io_rayclusters.yaml
[kubernetes-openapi]: https://github.com/kubernetes/kubernetes/blob/v1.33.9/api/openapi-spec/swagger.json
[local-amd64-build]: https://app.buildbuddy.io/invocation/c97a4136-f13f-4c8f-84da-0a84020672ba
[ray-amd64-build]: https://app.buildbuddy.io/invocation/59b45584-519f-4b22-a86b-690828cd0510
[local-arm64-build]: https://app.buildbuddy.io/invocation/8507b869-c5a1-4e04-b3d9-a55d0e4d7b7e
[ray-arm64-build]: https://app.buildbuddy.io/invocation/66096a35-b1d5-45c9-95b1-b6164da32f7a

[kuberay-bootstrap]: https://app.buildbuddy.io/invocation/79d00f9d-e2d3-4192-94d6-4a54c0df818e
[kubelet-kernel-tunables]: https://github.com/kubernetes/kubernetes/blob/v1.37.1/pkg/kubelet/cm/container_manager_linux.go
[buildbuddy-kernel-support]: https://github.com/buildbuddy-io/buildbuddy/issues/13523
[buildbuddy-kernel-5-15]: https://github.com/buildbuddy-io/buildbuddy/blob/90aac2865273fa6a83068f2b42aa1b028a092cff/enterprise/vmsupport/kernel/microvm-kernel-x86_64-v5.15.config
[buildbuddy-kernel-6-18]: https://github.com/buildbuddy-io/buildbuddy/blob/90aac2865273fa6a83068f2b42aa1b028a092cff/enterprise/vmsupport/kernel/microvm-kernel-x86_64-v6.18.config
