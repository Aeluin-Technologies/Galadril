# Vision execution deployments

The current Vision Deployment and OCI image still start the Python service.
This overlay renders the isolated network for a future distributed deployment.
It contains a namespace and network policies. The controller, operator, compute
cluster, images and credentials are supplied separately.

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

Build the Rust controller and scientific environments as separate immutable OCI
artifacts, then compose the controller and its immediate child for each mode.
The current base is the digest-pinned `bristroless_python` image and the existing
Vision image contains a single large Python layer graph. Preserve the locked
scientific closure for each capability while measuring separate CPU, CUDA and
causal profiles. Keep the final reference and platform-specific digests with the
release evidence. Use the same frozen dependencies in the bridge and workers
when a trusted worker factory crosses Ray's serialization boundary.

## Distributed network

The candidate operator pin is KubeRay `1.7.2`, paired with Ray `2.59.0` from
`uv.lock`. Use a `RayCluster` named `vision` in the `vision-ray` namespace.
The checked-in policies use KubeRay's generated pod labels. The controller should
carry `app.kubernetes.io/name=vision` and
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

Configure Ray token authentication together with Ray TLS. Provision each
endpoint's certificate, key and CA outside the repository. Ray Client uses
`RAY_USE_TLS` and Ray's certificate-file settings. Give the client certificate a
trusted identity and ensure certificates of accepting servers cover their
actual service or pod addresses. Mount Ray credentials only where needed.
KubeRay's optional automatic mTLS provisioning in this operator series requires
an alpha feature gate and cert-manager. This overlay leaves certificate issuance
to the cluster's existing PKI. [Ray token authentication][ray-auth],
[Ray Client TLS wiring][ray-client-tls], [Ray TLS guides][ray-tls],
[KubeRay mTLS status][kuberay-mtls].

Keep API access scoped to the autoscaler and give workers no Kubernetes token.
The autoscaler needs a separate egress rule for the site's Kubernetes API and
namespace-scoped RBAC. Add narrowly scoped connector egress for individual
worker roles once their runtime needs and workload identities are known.
The current Istio policy permits the existing Vision identity to contact
Gateway and Scribe. Per-worker access must preserve those workload boundaries
as well as the per-command authorization rules. A Ray cluster is one trusted
compute domain. Treat its network policy and TLS as workload-level controls
while maintaining GOL scope, RLS and tenant-qualified model state at the
application boundary.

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
configuration. These commands do not start a cluster.

```sh
kubectl kustomize infrastructure/kubernetes-overlays/vision-ray
bazel test --config=ci --lockfile_mode=error //infrastructure/docker/tests:test_vision_runtime_deployment
```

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
