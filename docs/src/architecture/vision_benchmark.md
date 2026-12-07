# Vision Rust qualification and performance

Vision Rust owns admission, execution and persistence. Local supervises
scientific processes directly. Ray Managed and Ray External use the same
Ray backend. KubeRay can provision the physical capacity for Ray External.

## Qualify the functional path first

For each backend, publish the same immutable pipeline with the pinned
SigLIP2 CPU INT8 model and a real PostgreSQL sink. The one-record fixture
uses Gateway authorization and the same Kafka and GOL contracts as the
service. It checks the inference result, LI-ESKG resolution, the durable graph
and vector, the drained authorization outbox, and both allowed and denied
SpiceDB reads. The fixture bundles its model adapter in its qualification
images so every scientific interpreter keeps Python isolation.

```sh
bazel test --config=ci --config=ci-test --config=release \
  --lockfile_mode=error --nocache_test_results \
  //tests/e2e:vision_kafka_smoke_rust_local
bazel test --config=ci --config=ci-test --config=release \
  --lockfile_mode=error --nocache_test_results \
  //tests/e2e:vision_kafka_smoke_rust_ray_managed
```

Run the service scenarios against the same candidate revision. Run the
KubeRay scenario on an isolated runner with a ready Kubernetes API and a
schedulable node. The [runner prerequisites](../../../infrastructure/kubernetes-overlays/vision-ray/README.md)
document the kernel checks. Use separate evidence for CPU, GPU and distributed
execution. A successful image build establishes packaging and target architecture.

## Compare workloads and resources

Measure a sustained authorized workload only after its functional checks pass
in the corresponding topology. Use the same input cohort, model weights and
precision, GOL policy, and durable result oracle. Keep retail observations and
their entity proposals consistent with the dataset's immutable business identity.
A high similarity score can associate two conflicting SKUs. The fenced sink
rejects the incompatible proposal and rolls back its writes.

- **Matched slots.** Use the same number of admitted execution slots and the
  same partitioning. Record the resources each mode needs to sustain that load.
- **Matched hardware.** Fix the total CPU, RAM and accelerator budget. Tune the
  number of admitted slots and supported batch sizes for each backend. Include
  the controller, adapter, Ray Head, Object Store and workers in the budget.
- **Resource settlement.** Run the same workload from a cold start, repeat
  after warmup, then drain. Measure observed eviction and physical resource
  release. Check recovery after a worker loss and the behavior of a second
  tenant under contention.

Each completed result must match its original command and durable sink
outcome. Start the request clock at Kafka publication and stop it at the
verified sink observation. If a separate Intake scenario starts at the upload,
record that boundary explicitly. Report throughput, p50, p95 and p99 with the
sample size, plus outbox settlement time. Sample total CPU, RAM, GPU and VRAM
at idle, during ramp-up, at sustained load and after drain. Record concurrency,
queue saturation, per-tenant progress and cold model load. Do not compute
comparative rates from incomplete work. Keep bounded progress and failure
counts as diagnostics for incomplete runs.

Use OpenTelemetry spans to locate queue wait, model loading, worker execution,
Kafka transfer and persistence. Use Pyroscope on the processes that dominate
CPU or wait time. Compare backend tuning only if it preserves authorization,
resource accounting and the exact durable outcome. Record the revision, image
identity, runner limits, workload provenance and the supporting invocation with
every result.

## Evidence available

- Intake has promoted an exact Gateway-authorized raw observation through
  Redpanda to a native Vision command with durable GOL lineage.
  [BuildBuddy proof](https://app.buildbuddy.io/invocation/67d29195-36a2-4ee0-b3bd-41a36f940aca)
- Both scientific launcher variants have loaded the SigLIP2 fixture alias in a
  separate isolated Linux interpreter. The earlier Local service run stopped at
  model loading. End-to-end results belong to the subsequent qualification run.
  [Launcher tests](https://app.buildbuddy.io/invocation/8aa014ed-79dc-4388-8997-9bb51d9de5da)
- Real Ray CPU tests exercised generation reattachment and actor retirement
  through native GCS and Ray Client. They qualify the backend lifecycle.
  [BuildBuddy adapter tests](https://app.buildbuddy.io/invocation/9564cc28-ced7-4c81-b0c8-ab38910d48e2)
- The current BuildBuddy KubeRay runner lacks the kernel keyring sysctls that
  kubelet requires. No GPU or VRAM workload has been qualified.
  [Runner diagnosis](https://app.buildbuddy.io/invocation/79d00f9d-e2d3-4192-94d6-4a54c0df818e)

Historical migration experiments are recorded on [PR #196](https://github.com/Aeluin-Technologies/Galadril/pull/196).
The Rust backends still need comparable completed workload measurements.
