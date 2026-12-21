# Isolated acquisition example

This optional Kustomize component adds one worker for the synthetic tenant
`lab`, group `sensors`, worker `north`. The base stays unchanged. From
an operator-owned sibling overlay under `infrastructure/`, render the
following with the pinned kubectl. Do not set a global namespace on the
overlay. The worker must stay outside the application namespace.

```yaml
resources: [../kubernetes]
components: [../kubernetes/acquisition]
```

Use the reviewed Linux amd64 Intake JVM or Native image by immutable digest
in place of the deliberately invalid registry reference. The image
entrypoint stays intact. Only the argument `--acquire` selects this role.
No cluster deployment, live certificate, provider access or working CNI is
asserted by this example.

The worker alone mounts a dedicated 4 MiB memory-backed `emptyDir` for
[Snappy extraction](../../../services/intake-kotlin/README.md#operating-limits)
at `/run/intake-runtime`. Keep it separate from `/tmp` and every other
replica. The worker runs as UID and GID 65532 with the same `fsGroup`.
Kubernetes `emptyDir` does not express a directory mode or mount flags.
Require the container runtime to enforce and verify ownership 65532:65532,
mode 0700, executable mappings, `nosuid` and `nodev` there and `noexec` on
`/tmp` before activation. A container restart retains the volume. Recreate
the Pod to discard extracted files.

## One generation per rollout

Create immutable Secrets out of band. Never put credentials or rendered
Secret objects into Git, plugin metadata or Studio. The following two
documents illustrate the correspondence of operator-owned selectors.

* In namespace `acquire-lab-north`, `north-v1` contains `profile.json`
  and a dedicated random 32-byte binary value under `worker-key`. Use a
  scoped upstream account if required. The sample uses anonymous HTTPS.
* In `galadril`, `acquisition-policy-v1` contains `policy.json` and that
  same binary value under `north`. The patch projects the latter as
  `keys/north` for the Gateway container only. Keep the aggregate within
  the Kubernetes Secret size limit. No driver receives the worker key.

```json
{
  "worker": "north",
  "gateway": "https://jobs.example.org:8443",
  "profiles": [{
    "connection": "station", "selection": "current", "driver": "http",
    "host": "feed.example.org", "port": 443, "path": "/snapshot",
    "timeoutMillis": 2000, "maxBytes": 16384, "username": "", "credential": ""
  }]
}
```

```json
{
  "version": 1,
  "connections": [{
    "tenant": "lab", "id": "station", "connector": "http", "worker": "north",
    "classification": "restricted", "group": "sensors", "selections": ["current"],
    "purpose": "monitoring", "retention_days": 7,
    "min_interval_seconds": 300, "max_bytes": 16384
  }],
  "plugins": []
}
```

Both processes read the mounts at startup. Suspend affected sources,
drain or let outstanding leases expire, then stop the worker. Provision
new Secret names and a new key together. Replace Gateway and check
readiness before restarting the worker with matching selectors. Recreate
implies Gateway downtime. Changes are not atomic across workloads. Keep
sources suspended until an authorized probe succeeds. Delete obsolete
Secrets and never roll back a revoked key. For other tenants, use a
separate namespace, worker ID, key, identity, network rules and resources.
Extend the single Gateway policy, inbound client selector list and key
projection explicitly. Do not give tenants pod, Secret, label or policy
write permissions.

## Private networking

Provision a certificate in `acquisition-tls` and a private DNS name resolving
to the dedicated ClusterIP. Match the listener, route, certificate and
profile exactly. Both runtimes must trust the chain. Reject rollout if the
controller generates external exposure. The proxy terminates HTTPS and
calls Gateway through the existing ambient waypoint. Only its Istio identity
can use the additional waypoint rule for the two exact POST paths. Gateway
must authenticate each worker request independently. Public Envoy and
public Kubernetes routes gain no permission. No worker Service exists.

Replace the documentation address `192.0.2.17/32` and feed hostname as a
pair. Use a dedicated approved destination. Block metadata, node and other
cluster addresses in the infrastructure firewall. Require a NetworkPolicy
enforcing CNI and verify post-translation service matching, actual CoreDNS
and OTLP pod labels, proxy readiness and denial of every other destination
before activation. Kubernetes policies are additive. Prevent additional
allow policies and secure DNS separately against arbitrary queries.
See [Kubernetes NetworkPolicy limits](https://kubernetes.io/docs/concepts/services-networking/network-policies/).
Do not enable service mesh injection or shared sidecars in the worker
namespace without requalifying the isolation boundary.

Run `bazel test --config=ci --config=ci-test //infrastructure/kubernetes:acquisition_policy_test`
on BuildBuddy to render the overlay and check grants, mounts and routes.
The test does not exercise a live Kubernetes network.
