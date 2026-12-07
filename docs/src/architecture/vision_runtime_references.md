# Vision runtime design references

This research record informs the migration from the Python Vision service at
`75c12e1ef` (PR #195). The design choices below require Galadril verification.
The performance results in the cited publications belong to their workloads.

## Repository baseline

The Python service discovers published revisions, admits tenant-scoped commands,
controls actor pools, and routes results through Kafka. The Python model adapter
already shares model initialization, and native inference retains its admission
slot until the underlying computation exits. The sink keeps PostgreSQL, AGE,
pgvector, and the authorization outbox in one transaction. Identity resolution
requires one configured actor replica and verifies catalogue row revisions under
a transaction lock before publishing a resolution. The Rust migration needs to
preserve those behaviors and the existing Gateway authorization checks.
[Vision service](vision_service.md) · [Vision source and baseline contracts](../../../platform/vision/README.md)

The repository locks Ray at 2.59.0, Python Protobuf at 6.33.6, gRPC at 1.81.1,
PyTorch at 2.14.1, and CPU/GPU ONNX Runtime at 1.31.1. The scientific packages
include local Eru, Amarth, and `galadril-inference` packages. TensorFlow has no
package entry in this baseline lockfile. Treat it as a separate worker compatibility
requirement and verify its supported model and environment explicitly. The Rust
Registry client already uses Prost/Tonic 0.14, and the baseline locks Tokio at
1.54.1. The checked-in Vision configuration names KubeRay's Ray Client endpoint as
an option. The repository has no pinned KubeRay operator or RayCluster manifest
at this revision, so a deployable distributed mode also needs an explicit operator
and image compatibility check.
[Python lockfile](../../../uv.lock) · [Rust lockfile](../../../Cargo.lock) · [Registry crate](../../../platform/registry/Cargo.toml) · [Vision connectors](../../../infrastructure/kubernetes/connectors.yaml)

The migration adds a staged CPU `RayCluster` and checks its schema against
KubeRay 1.7.2. The Ray Core backend is shared by Managed and external modes.
Use `RayCluster` for the continuous Kafka consumers. Evaluate a finite entry
point before `RayJob` can own a temporary cluster for a bounded workload.
The staged manifests and CPU OCI evidence are tracked with the topology.
[Ray deployment and qualification](../../../infrastructure/kubernetes-overlays/vision-ray/README.md)

## Evidence from other systems

| Source | Published design | Implication for Vision |
| --- | --- | --- |
| Google Pathways | A single logical controller schedules an asynchronous dataflow. Control operations overlap across data dependencies, and transfers use dedicated device interconnects. | Compile immutable publication routes once, schedule independent ready work in parallel, and prepare model workers ahead of dispatch when publication, authorization, and resource state allow it. Keep payload transfer separate from dependency and authorization metadata. Preserve the existing single-input and forwarding union semantics. [Pathways paper](https://research.google/pubs/pathways-asynchronous-distributed-dataflow-for-ml/) |
| Ray and Anyscale | Ray separates task control from distributed object transfer. Anyscale found driver delays from queued ready-argument callbacks and redundant location subscriptions, and reduced the amount of shared GCS work. | Keep one owner for each coherent mutable scheduling state and process backend completions once. Compare per-completion versus batched control updates and measure queue age and contention before partitioning. Avoid materializing outputs on the driver when the consumer can use an authorized reference. [Ray paper](https://www.usenix.org/conference/osdi18/presentation/moritz) · [Anyscale scaling study](https://www.anyscale.com/blog/how-we-scaled-ray-from-batch-inference-to-10000-node-training-clusters) |
| Pinterest | Pinterest moved a batch inference path to Ray Data and overlapped CPU preprocessing, GPU inference, and writes across heterogeneous workers. It reported reducing one production runtime from 60 to 15 minutes. | Evaluate the overlap on a large scientific workload with separately measured CPU, GPU and I/O stages. Compare it to the same admitted work and capacity in Local. [Pinterest engineering](https://medium.com/pinterest-engineering/ray-infrastructure-at-pinterest-0248efe4fd52) |
| Spotify | Spotify used Ray Datasets to construct content recommendation graphs and build dedicated batch predictors and evaluators. Its managed platform integrated with Flyte. | Evaluate scientific transforms as independently executable, versioned data-plane stages. Keep admission, causal dependencies and publication scoped to a Vision computation. [Spotify engineering](https://engineering.atspotify.com/2023/02/unleashing-ml-innovation-at-spotify-with-ray) |
| Cloudflare Omni and Infire | Omni supervises model-specific processes and environments, communicating through IPC and giving large request bodies a direct path. Infire is Cloudflare's own Rust inference engine with continuous batching, paged KV state, and kernel-level scheduling. | Supervise per-profile workers, use measured RAM and VRAM reservations, and evaluate bounded adaptive batching only for scientific adapters with compatible batch semantics. Start with hard reservation bounds. Cloudflare's VRAM overcommit and kernels depend on its stack. [Omni](https://blog.cloudflare.com/how-cloudflare-runs-more-ai-models-on-fewer-gpus/) · [Infire](https://blog.cloudflare.com/cloudflares-most-efficient-ai-inference-engine/) |
| Discord | Dagster owns scheduled workflow logic, KubeRay provisions the selected infrastructure, and Ray executes the workload. Discord's X-Ray provides a cross-cluster operational view. | Keep publication, admission and sequencing in Rust. Configure node profiles and service identities explicitly. Correlate provision, queue, execution, drain, and storage signals while keeping sensitive payloads out of telemetry. [Discord engineering](https://discord.com/blog/from-single-node-to-multi-gpu-clusters-how-discord-made-distributed-compute-easy-for-ml-engineers) |
| Roblox | Persistent actors retain small models. Internal concurrency and reduced serialization improve online serving. Independent server-local Ray clusters favor latency at the cost of model duplication and fault-tolerance tradeoffs. | Compare headless local scientific processes with managed local Ray. Keep explicit actor CPU and concurrency settings and measure native thread pools. Apply a resident model cache only within a declared sharing boundary. [Roblox engineering](https://www.anyscale.com/blog/roblox-guest-blog-fast-and-efficient-online-model-serving) |
| Uber | Its job controller provisions ephemeral clusters, chooses GPU and locality profiles, and cleans up idle clusters. A custom resource manager accounts for demand and supports priority, resource sharing, and preemption. | Use worker profile demand for physical scaling, bound tenant reservations, and retire idle leases with hysteresis. Evaluate ephemeral cluster teardown separately for dedicated batch workloads. Keep eviction and preemption subject to drain and durable recovery. [Ray setup](https://www.uber.com/us/en/blog/ubers-journey-to-ray-on-kubernetes-ray-setup/) · [Resource management](https://www.uber.com/gb/en/blog/ubers-journey-to-ray-on-kubernetes-resource-management/) |
| OpenAI | Production inference routing accounts for capacity, accelerator type, instance load, context length, and cache availability. Optimizations include avoiding synchronization and redundant memory movement. | Score eligible warm workers by queue age, model affinity, locality, and resource pressure. Compare against a simple fair scheduler using mixed-tenant workloads. Check cold-tenant tail latency and successful-work cost alongside cache hit rate. The described routing implementation belongs to OpenAI. [OpenAI inference engineering](https://openai.com/index/gpt-5-6-frontier-intelligence-efficiency/) |

## Ray 2.59.0 and KubeRay boundaries

| Capability | Verified version or stability | Use in Vision |
| --- | --- | --- |
| Actor lifecycle and placement | Ray Core provides public actor submission/options, explicit CPU/GPU and logical memory/custom resource requirements, and placement groups. The tagged default locality rule applies to tasks. Placement group topology strategy is present in the tag with limited topology forms and is documented as alpha. | Supply explicit requirements. Keep warm actor selection and tenant/resource admission in Rust. Enforce physical limits in the deployment and scientific worker. Reserve topology-aware gang placement for measured, multi-worker use. [Resources](https://github.com/ray-project/ray/blob/ray-2.59.0/doc/source/ray-core/scheduling/resources.rst) · [Scheduling](https://github.com/ray-project/ray/blob/ray-2.59.0/doc/source/ray-core/scheduling/index.rst) · [Pinned placement API](https://github.com/ray-project/ray/blob/ray-2.59.0/python/ray/util/placement_group.py) · [Topology guide](https://docs.ray.io/en/latest/core/scheduling/placement-group.html#alpha-topology-strategy-scheduling) |
| Actor termination and retries | Ray exposes `ray.kill` and documents retry/restart behavior. Forced termination can skip cleanup, and a call error can represent an unknown outcome. | Drain cooperatively first. Let Vision own retry eligibility, durable fencing, and replacement. Release capacity after authoritative quiescence or process termination. Resolve unknown outcomes through reconciliation. [Actor termination](https://github.com/ray-project/ray/blob/ray-2.59.0/doc/source/ray-core/actors/terminating-actors.rst) · [Actor fault tolerance](https://github.com/ray-project/ray/blob/ray-2.59.0/doc/source/ray-core/fault_tolerance/actors.rst) |
| Payload movement | `ObjectRef` supports passing dependencies without first fetching values into the driver. Same-node NumPy views can use zero-copy deserialization from Plasma. Cross-node movement and other value types have different costs. Tensor direct transport exists in this tag and uses experimental Ray APIs for supported GPU/CPU paths. | Pass opaque references inside a trusted runtime for authorized consumer operations. Record ownership, size, tenant scope, and lifetime in Vision. Use durable storage or replay for recovery. Benchmark serialization and copy counts by payload type and residency before enabling experimental GPU transfer. [Serialization](https://github.com/ray-project/ray/blob/ray-2.59.0/doc/source/ray-core/objects/serialization.rst) · [Pinned actor API](https://github.com/ray-project/ray/blob/ray-2.59.0/python/ray/actor.py) · [Direct transport API](https://docs.ray.io/en/latest/ray-core/api/direct-transport.html) |
| Streaming scientific workloads | The tagged Ray Data API provides lazy `map` and `map_batches` transformations, iterator-based consumption and an explicit `TaskPoolStrategy` concurrency cap. The executor manages blocks and applies backpressure using resource budgets. | Use Ray Data for compute over independently replayable partitions. Set operation and storage budgets at Vision and enforce physical resource limits in the deployment. Validate spill and drain behavior under saturation. [Pinned dataset API](https://github.com/ray-project/ray/blob/ray-2.59.0/python/ray/data/dataset.py) · [Pinned execution internals](https://github.com/ray-project/ray/blob/ray-2.59.0/doc/source/data/data-internals.rst) |
| Control plane improvements | The 2.59.0 changelog includes placement-group retry-storm prevention, worker lease cancellation and tombstone fixes, and batched local object frees. Anyscale's 10,000-node study includes nightly measurements, and the Anyscale Runtime has a separate distribution and release lifecycle. | Treat verified upstream changes as properties of the pinned implementation. Ray's internal GCS and raylet protocols and managed features stay outside the Vision contract. [Release notes](https://github.com/ray-project/ray/releases/tag/ray-2.59.0) · [Anyscale Runtime](https://docs.anyscale.com/runtime) |
| Elastic pod capacity | The tagged KubeRay guide shows demand-driven worker groups with minimum replicas of zero and idle scale-down. An actor or externally referenced object can keep a worker busy, and a RayCluster still has a head. | Distinguish model, worker pod, and cluster lifetimes. Evict idle models, drain/invalidate their actor assignments and release references, then measure worker scale-down. Report resident driver, head, and object-store cost separately. [KubeRay autoscaling](https://github.com/ray-project/ray/blob/ray-2.59.0/doc/source/cluster/kubernetes/user-guides/configuring-autoscaling.md) |
| Network connection and trust | Ray Client is an interactive client; the pinned guide describes a default 30-second reconnect grace period before references are dropped. Ray's security model assumes trusted code in a restricted network. | Keep an authenticated, supervised adapter near the cluster with a native driver connection for steady distributed workloads. Keep Ray administrative endpoints and object references inside its trust domain. Use workload and tenant authorization at Vision and enforce infrastructure isolation outside Ray. [Pinned Ray Client guide](https://github.com/ray-project/ray/blob/ray-2.59.0/doc/source/cluster/running-applications/job-submission/ray-client.rst) · [Ray security model](https://docs.ray.io/en/latest/ray-security/index.html) |

## Transport decisions to validate

Use one versioned control contract with validated worker and command identities,
lease/fence, deadlines, and explicit outcomes. Give binary payload references a
separate lifetime and authorization contract so serving an operation does not
require putting its tensors or credentials into the control message. Bound the
frame or RPC size before allocation, and bound per-worker queues and in-flight
bytes independently of a per-tenant admission limit.

| Topology | Transport candidate | What to verify |
| --- | --- | --- |
| Local worker and same-process-tree managed Ray driver | Length-delimited child pipes or a private Unix-domain socket. Protobuf can carry the contract over either. Child pipes simplify peer ownership, and a private socket allows an independently supervised sidecar. | Process identity, size limits, simultaneous read and write under backpressure, parent loss, hanging worker shutdown and reaping, warm overhead, extra copies, and cheap idle state. |
| Cluster-local distributed adapter | Use the same IPC if the Rust and adapter processes share a pod. Use authenticated gRPC/Protobuf across a network boundary, with deadline propagation and predeclared streaming limits. | Peer workload identity, reconnect/fencing, bounded server and client buffers, duplicate effects, and comparison of latency and CPU against same-pod IPC. Treat RPC timeout and cancellation as requests to stop. Require an independent quiescence proof for resource release. |
| Large payloads | Pass storage references with verified scope and immutable version, or backend-scoped handles for authorized same-runtime operations. Consider device-aware transfer on GPU only when compatible actors can exchange buffers safely. | Bytes copied and traversing Vision, spill and cleanup, ref ownership after worker/driver loss, wrong-tenant or stale-generation rejection, and recoverability by replay. |

Protobuf provides generated types and schema evolution across Rust and Python.
Validate enum variants, required business fields, and length constraints after
decoding. Reserve removed fields and preserve their wire identifiers. Transport
framing, liveness, backpressure, and application authorization remain explicit
responsibilities. [Protobuf best practices](https://protobuf.dev/programming-guides/dos-donts/) · [gRPC deadlines](https://grpc.io/docs/guides/deadlines/) · [gRPC cancellation](https://grpc.io/docs/guides/cancellation/)

## Qualifying Ray Data for large scientific workloads

Start with backfills of independent prepared temporal windows. Each complete
window is the unit of scientific work. Splitting a time series across Ray blocks
changes the lag and conditioning evidence available to PCMCI. Vision may
prepare independent, already authorized windows concurrently as dependencies
clear. A fixed-size task pool runs Amarth PCMCI and streams results keyed by
window identity. Order can vary by execution. The CPU qualification uses
synthetic time series with independently known lags and compares all returned
edge statistics to direct execution of the same kernel.
[CPU qualification](../../../platform/vision/execution_adapter/qualification/test_ray_data_pcmci.py)

The qualification loads a small fixture manifest through `from_items`. For a
large backfill, pass scoped immutable input versions to a streaming reader and
stage large results outside the driver. Keep Ray object references within the
backend's trust domain and persist replayable storage references with their
tenant and revision. Vision owns the GOL checks, task dependencies, resource
reservation, recovery, cancellation and result commit. Re-execution of a
scientific item must have no external effect. Hold the reservation until the
backend proves quiescence. Ray's backpressure and task limits complement
deployment limits on worker memory, spill volume and aggregate resources.

Compare bounded Local execution and Ray Managed on an identical authorized
window manifest, including identical sample order, numerical settings, native
thread counts and CPU and RAM limits. Record completed windows and pipeline
throughput, p95/p99, total CPU and peak RSS, spill bytes, queue saturation,
first-result latency, and time to release capacity. Use OpenTelemetry spans for
input, transform, output and drain, and Pyroscope to compare scientific kernel,
serialization and scheduling cost. Carry the experiment to GPU-capable model
backfills only with pinned models, equivalent preprocessing and hardware, and
measured GPU utilization and VRAM recovery. Deployment or performance decisions
require workload evidence beyond the CPU qualification.

## Engineering and measurement

Apply Galadril ownership conventions and the Rust API guidelines at the public
boundary. Use strongly typed transitions and narrow worker ports, default to
ownership or borrowing, and use bounded channels for an asynchronous state owner.
Track task lifetime through shutdown and explicitly join tasks whose resources
outlive a cancelled caller. Keep the implementation in safe Rust. Use ASVS for
applicable service API validation, authorization, transport, configuration and
logging controls. Use NIST SSDF for source and artifact provenance, reviewed
changes, and source-matched automated verification.
[Galadril engineering](../../../.agents/references/ENGINEERING.md) · [Galadril concurrency](../../../.agents/references/CONCURRENCY.md) · [Google Rust Style Guide](https://google.github.io/styleguide/rustguide.html) · [Microsoft Pragmatic Rust Guidelines](https://microsoft.github.io/rust-guidelines/guidelines/index.html) · [Rust API Guidelines](https://rust-lang.github.io/api-guidelines/checklist.html) · [Rustonomicon](https://doc.rust-lang.org/nomicon/) · [Tokio shutdown](https://tokio.rs/tokio/topics/shutdown) · [OWASP ASVS](https://asvs.owasp.org/) · [NIST SSDF 1.1](https://csrc.nist.gov/pubs/sp/800/218/final)

Use deterministic transition and randomized operation-sequence tests for
reservation conservation, stale completions, duplicate requests, and durable
recovery. Loom can explore interleavings if a new shared-memory primitive
requires custom synchronization. Verus could check a small pure reservation
model if the implementation can share its types or transition logic. Neither
can establish the behavior of native scientific kernels or a Ray deployment.
[Loom](https://docs.rs/loom/) · [Verus](https://github.com/verus-lang/verus)

Compare Python Vision, Rust Local, Rust Ray Managed, and the distributed Ray
path using the same workload version, arrival schedule, payload sizes, model
profiles and machine limits. Run a control-only workload, an execution transport
workload with a fixed result and independent scientific CPU and GPU workloads.
Record throughput, end-to-end p50/p95/p99, queue age, per-tenant fairness,
allocations and copies, worker and service RSS, CPU/GPU time, VRAM and peak/idle
Ray component costs. Test idle-to-first-operation and drain-to-resource-release,
warm steady state and burst/saturation, and verify output, authorization and
replay equivalence before comparing efficiency. Keep distributed and accelerator
results labeled with the hardware and topology actually tested.
