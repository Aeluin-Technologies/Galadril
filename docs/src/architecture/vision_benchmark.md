# Vision Rust qualification and performance

Vision Rust owns admission, execution and persistence. Local supervises
scientific processes directly. Ray Managed and Ray External use the same
Ray backend. The External mode connects to an operator-managed Ray cluster.

## Qualify Vision Local

Publish the immutable pipeline with the pinned SigLIP2 CPU INT8 model and a
real PostgreSQL sink. The one-record fixture
uses Gateway authorization and the same Kafka and GOL contracts as the
service. It checks the inference result, LI-ESKG resolution, the durable graph
and vector, the drained authorization outbox, and both allowed and denied
SpiceDB reads. The fixture bundles its model adapter in its qualification
images so every scientific interpreter keeps Python isolation.

```sh
bazel test --config=ci --config=ci-test --config=release \
  --lockfile_mode=error --nocache_test_results \
  //tests/e2e:vision_kafka_smoke_rust_local
```

Run the Local service and plugin scenarios against the same candidate
revision. Defer the KubeRay topology to its own PR. A successful image build
establishes packaging and target architecture. CPU, GPU and distributed
execution require separate evidence.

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
- Rust Local passed the one-record workflow on `76d6cb2f`. The result includes
  a 768-dimensional SigLIP2 CPU embedding, completed inference, resolution and
  sink executions, a persisted graph and vector, and verified SpiceDB access.
  [Rust Local proof](https://app.buildbuddy.io/invocation/cf5fb919-0444-4244-861a-0ca79a85652a)
- Real Ray CPU tests exercised generation reattachment and actor retirement
  through native GCS and Ray Client. They qualify the backend lifecycle.
  [BuildBuddy adapter tests](https://app.buildbuddy.io/invocation/9564cc28-ced7-4c81-b0c8-ab38910d48e2)
- GPU and VRAM qualification remains pending.

Historical migration experiments are recorded on [PR #196](https://github.com/Aeluin-Technologies/Galadril/pull/196).
The Rust backends still need comparable completed workload measurements.
