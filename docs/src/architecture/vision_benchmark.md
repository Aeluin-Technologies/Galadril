# Vision migration benchmarks

## Python application baseline

The production Python source is `75c12e1efaa0346146b4b1599bd18f92df558e54`
from PR #195. `admission_benchmark` exercises its real `PipelineExecutor`
against a published sink route, with an in-process admission fixture and a
constant sink receipt. The fixture has one tenant, one request in flight,
one immutable revision, and a 1,024-element embedding. A command encodes
to 9,184 UTF-8 bytes. The executor receives a prebuilt command. Encode and
decode each process the same payload in their own measurement phase.

```sh
bazel run --lockfile_mode=error //platform/vision/tests/application:admission_benchmark -- \
  --iterations 20000 --warmup 1000
```

For a checkout with the locked Python 3.13 environment already installed,
the benchmark also runs directly from source.

```sh
PYTHONDONTWRITEBYTECODE=1 \
PYTHONPATH="$PWD/platform/vision/src:$PWD/platform/pipeline/src:$PWD/platform/ontology/src" \
  uv run --frozen --no-sync python platform/vision/tests/application/admission_benchmark.py \
  --iterations 20000 --warmup 1000
```

Three fresh Python processes on arm64 macOS 26.6.2 with eight logical CPUs,
CPython 3.13.15 and Pydantic 2.14.1 produced these medians across runs.
Each process warmed up 1,000 operations and measured 20,000 per phase.

| Phase | p50 (µs) | p95 (µs) | p99 (µs) | Operations/s | Process CPU (s) |
|---|---:|---:|---:|---:|---:|
| Application | 7.00 | 9.54 | 11.88 | 133,787 | 0.1494 |
| JSON encode | 39.92 | 52.13 | 56.75 | 23,715 | 0.8422 |
| JSON decode | 36.67 | 47.08 | 51.75 | 26,275 | 0.7593 |

The median from route construction through the first receipt was 167 µs,
with a range of 139–176 µs. Process peak RSS was 52.8 MiB including Python
imports and the benchmark's storage for latency samples. Application
throughput ranged from 131,080 to 135,445 operations per second. These
timings include the measurement loop and cover a single, warm control path.
The benchmark fixture uses an in-process authorization decision. Kafka,
Ray, PostgreSQL, scientific inference and GPU execution are outside this
measurement. Comparison requires the same command, machine and workload.

## Paired Python and Rust command codec

The paired run uses the same content with a 20-character revision acceptable
to the native publication contract. Both decoders receive the exact same
9,200-byte command with SHA-256
`4989b861c94a1830d951896f9e90735319e8047a7608a670065f14d43a7e5614`.
The benchmark checks that the Rust encoder returns an equivalent JSON value.
The two serialized representations have the same size.

```sh
VISION_BENCHMARK_COMMAND="$(mktemp)"
export VISION_BENCHMARK_COMMAND
bazel run --lockfile_mode=error //platform/vision/tests/application:admission_benchmark -- \
  --revision aaaaaaaaaaaaaaaaaaaa --command-output "$VISION_BENCHMARK_COMMAND"
cargo test --locked --release -p galadril-vision --test admission_benchmark -- \
  --ignored --nocapture
```

The following rows report medians across three paired runs on the same
machine and with the same warmup and sample count as the Python baseline.
The Rust compiler was 1.99.0 with release optimization and LTO. To fit the
available disk, the local Rust executable linked the current `admission.rs`,
`publication.rs` and Registry graph validator verbatim, using the matching
Registry block limit and locked direct dependencies. It omitted the other
Vision service libraries. The full Cargo target remains to be verified.

| Phase | Runtime | p50 (µs) | p95 (µs) | p99 (µs) | Operations/s |
|---|---|---:|---:|---:|---:|
| JSON encode | Python | 42.08 | 45.38 | 72.92 | 23,127 |
| JSON encode | Rust | 28.29 | 29.75 | 42.79 | 34,673 |
| JSON decode | Python | 36.46 | 41.92 | 59.17 | 26,630 |
| JSON decode | Rust | 19.54 | 25.79 | 33.33 | 47,708 |

The native route check had a median p50 of 42 ns and a median p95 and p99
of 84 ns, at the clock's measurement granularity. This pre-GOL check runs
tenant, publication, kind, lane, retry and record-tenant validation on an
already decoded command. The Python application p50 of 7.63 µs includes
source parsing, construction of the GOL request, the fixture admission
context and a mock sink invocation. Those two phases have different work
and do not support a direct speedup ratio. The codec comparison covers only
one payload shape and does not establish pipeline throughput.

## Rust Local and Ray Managed round trip

Both Rust orchestrators drove the same Python fixture through their production
bridges. The fixture reserves one CPU worker, loads one model identity and
returns a small receipt for `{"batch":1}`. The test verifies every reply and
requires confirmed worker shutdown. A managed run uses the installed Ray
2.59.0 runtime on the same host and requires local sockets.

```sh
export VISION_BENCHMARK_ROOT="$PWD"
export VISION_BENCHMARK_PYTHON="$PWD/.venv/bin/python"
for vision_transport in local ray; do
  VISION_BENCHMARK_TRANSPORT="$vision_transport" \
    cargo test --locked --release -p galadril-vision --test transport_benchmark -- \
      --ignored --nocapture
done
```

Each fresh controller runs 50 warmup calls and 1,000 sequential samples.
The table gives medians across three alternating Local and Ray Managed
runs on the arm64 baseline machine. The local executable used the production
`vision-orchestration` crate and locked dependencies in a small standalone
Cargo package.

| Transport | p50 (µs) | p95 (µs) | p99 (µs) | Calls/s | First call (s) | Confirmed shutdown (s) |
|---|---:|---:|---:|---:|---:|---:|
| Local process | 41.13 | 46.33 | 61.75 | 23,801 | 0.095 | 0.010 |
| Ray Managed | 283.50 | 340.17 | 382.29 | 3,486 | 2.767 | 1.514 |

The first call includes backend startup, worker creation and model setup.
The warm samples include dispatch, framing, worker execution and response
correlation. Local p50 ranged from 39.88 to 85.38 µs and the slowest Local
p99 reached 831.83 µs. Ray Managed p50 ranged from 252.54 to 285.13 µs. The
runs include host scheduling noise. This experiment measures the control
path for small CPU receipts. It supplies no measurements for distributed
Ray, large tensors, multi-tenant load or scientific kernels.

## Service lifecycle baseline

### Paired CPU qualification

The CPU scenario uses the same Gateway, Intake, Registry, Redpanda, GOL and
PostgreSQL services in three fresh fixture projects. Each mode runs an ingress
container and one inference-worker container. Docker verifies three CPUs and
4 GiB per Vision role, with accelerator visibility disabled. The Ray Managed
candidate starts its own driver and uses the CPU scientific image. A separate
disposable owner database stores the managed controller's generation journal.
The controller's journal URI is absent from the scientific child environment.

The scenario projects the existing lifecycle fixture to one read-only inference
step. It submits the first 37 pinned retail observations as small text objects
through the public Gateway upload flow. All modes load `e2e_deterministic` and
produce the same expected 1,024-dimensional embeddings. For each request, the
observer reads the next result from the isolated Kafka partition and verifies
its model output and the matching completed PostgreSQL lease. The final request
also verifies accepted, running and completed lineage with a correlated Tempo
trace across Intake and Vision.

```sh
bazel test --config=ci --config=ci-test --lockfile_mode=error --nocache_test_results \
  //tests/e2e:vision_cpu_python \
  //tests/e2e:vision_cpu_rust_local \
  //tests/e2e:vision_cpu_rust_ray_managed
```

Each target has its own `vision-cpu-qualification.json` in the Bazel test
outputs after successful fixture teardown. It reports startup through consumer
readiness, the first upload through Kafka result, four warmup calls, and
nearest-rank percentiles and serial throughput from 32 further uploads. The
timings include Gateway staging and promotion, Intake, Vision and Kafka
observation. With 32 samples the p99 is the slowest observed request. The last
correlated Vision span has different scope between Python actor execution and
Rust command handling and serves only as a diagnostic alongside wall-clock
results. The scenario excludes sink effects, ensemble inference and GPU work.

The scenario's fixture tests and offline Compose resolution have passed. Two
Linux amd64 Python runs completed the Gateway upload but timed out waiting for
the first Kafka inference result. The repeat recorded zero durable fixture
executions, projected entities, authorization outbox rows, correlated failure
events and blocked PostgreSQL sessions. Fixture timeouts now record partition
watermarks from the object notification to the result and lineage topics.
[First Python CPU run](https://app.buildbuddy.io/invocation/56eaf3cb-096f-4a0e-b499-92027f3ce04d)
[Python CPU repeat](https://app.buildbuddy.io/invocation/6fb007ed-1f5c-4186-b2fd-c0446bf7a096)

The initial Linux amd64 Rust Local and Ray Managed runs timed out waiting for
Kafka readiness. The fixture volume was missing the trusted email Avro schema.
After adding it, Rust Local joined Kafka and promoted the input through Gateway.
The first result still timed out. The command and result partitions both had a
high watermark of zero. The Python retest located the exact promoted object in
the S3 notification topic, with the same zero command and result watermarks.
The observed common loss is between that notification and a Vision command.
[Initial Rust Local](https://app.buildbuddy.io/invocation/d6252064-76a4-4abb-9b90-e80328e55ecf) ·
[Schema-fixed Rust](https://app.buildbuddy.io/invocation/2fd2fbfc-d2e7-4693-85ae-cbda73b5af2d) ·
[Python notification proof](https://app.buildbuddy.io/invocation/e2bd12c1-7be3-496f-884e-c052e20c7d2d)

The earlier, broader Python lifecycle run hit the BuildBuddy free-tier
execution timeout. [Python lifecycle invocation](https://app.buildbuddy.io/invocation/21784f4f-78cc-424c-b8d6-bc4aadf7d8bf)

A later full Python run reached the Gateway upload and then timed out before
observing the terminal DAG state and drained authorization outbox. Its
diagnostic artifact contained no correlated failure events. Future failure
artifacts include bounded execution, entity and outbox counts to distinguish
the point of lost progress without recording pipeline payloads. [Full Python lifecycle rerun](https://app.buildbuddy.io/invocation/627f72eb-115b-49ea-9b42-ed757b63a121)

### Matched CPU load

The load scenario uses the same service graph, fixture model and per-role CPU
and RAM quotas as the serial comparison. It submits 144 retail observations
through 24 bounded client slots. The three-way comparison uses one execution
slot and one command partition per mode. A second comparison between Rust
Local and Ray Managed uses two execution slots, two command partitions and
the same physical CPU and RAM quotas. It verifies the configured Kafka
partition count before sending work. The uploads and worker reservations
remain bounded in both variants.

```sh
bazel test --config=ci --config=ci-test --lockfile_mode=error --nocache_test_results \
  //tests/e2e:vision_cpu_load_python \
  //tests/e2e:vision_cpu_load_rust_local \
  //tests/e2e:vision_cpu_load_rust_ray_managed \
  //tests/e2e:vision_cpu_load_two_slots_rust_local \
  //tests/e2e:vision_cpu_load_two_slots_rust_ray_managed
```

The observer polls one result partition and matches against each promoted
object key, including results that arrive ahead of the upload response.
It checks the embedding and exact PostgreSQL result identity. It reports
throughput and nearest-rank p95/p99 only after all results are verified.
Timing includes initial cold inference. The report also records peak pending
results, partial counts on failure and sampled CPU and memory for the two
Vision containers when their Docker statistics are available. Child process
and actor usage is charged to those containers. Gateway, Intake and broker
resource use is outside those figures. The deterministic model characterizes
this inference pipeline and its scheduling. Other model families and GPU
workloads require separate evidence.

[Python one slot](https://app.buildbuddy.io/invocation/dc9a9f89-fb12-4b55-b550-3f98ce398ee3) ·
[Rust Local one slot](https://app.buildbuddy.io/invocation/02b40f14-55fe-42e0-a73b-da16000bd135) ·
[Ray Managed one slot](https://app.buildbuddy.io/invocation/721e5e0d-6805-4524-9d8b-7291168b35e0) ·
[Rust Local two slots](https://app.buildbuddy.io/invocation/36ef50f0-1213-4c7e-9087-b1fdac473d6e) ·
[Ray Managed two slots](https://app.buildbuddy.io/invocation/b573bb9c-36c4-48bd-b639-3d90b5bdd4be)

### Full lifecycle fixture

Use the existing unmodified pipeline assertions for every deployment mode.
The full test includes 240 retail observations and 205 randomized-trial
observations, plus the single-record ingestion, authorization, causal,
retrieval, assistant, and retirement checks. The model fixture is deterministic
and runs on CPU.

```sh
bazel test --config=ci --config=ci-test --lockfile_mode=error \
  --nocache_test_results //tests/e2e:pipeline_lifecycle_benchmark
```

The test emits `vision-lifecycle-benchmark.json` after successful teardown.
The cohort elapsed times run from upload start to durable observations and
drained authorization outbox, then to the verified retail authorization
projection or randomized-trial causal estimate. Effective throughput divides
the observed row count by the first elapsed time. The publication milestone
includes authoring, review, publication, and readiness, in addition to
initializing Vision. Compare it alongside runtime-specific cold worker startup
when that signal is available.

The Vision timing histograms already record serialization, Ray round trip,
execution and persistence with bounded resource and phase labels. The Ray
round-trip window includes execution and queueing. Measure backend transport
separately using the same fixed request and receipt with a constant worker
response. Measure scientific kernels independently with identical models,
inputs, batch sizes and accelerators. When collecting end-to-end runs, keep
the deployment topology, CPU/RAM limits and model warmup consistent between
Python Vision, Rust Local and Rust Ray. Record workload provenance, per-tenant
throughput under contention, resource use while idle and recovery after drain.

The Python source run had 560 passing Vision tests. Eleven Docker-backed
tests errored during setup and two Docker-backed tests failed with the local
daemon socket unavailable. The causal test module was omitted from that run
after LightGBM failed to load `libomp.dylib`. The pinned Bazel 9.3.0 invocation
with `--lockfile_mode=error` reached analysis. The Linux Torch wheel exhausted
local disk space and BuildBuddy rejected anonymous artifact upload. No full
lifecycle timings, OCI result, GPU result, or Rust-versus-Python comparison
were obtained from that invocation. [BuildBuddy invocation](https://app.buildbuddy.io/invocation/816314e7-a5b3-4dc8-9e55-d364674f12c5)
