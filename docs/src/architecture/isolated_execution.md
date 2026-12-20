# Isolated execution

## Deployment decision

Treat all native input as hostile. Use the private execution deployment for new
multi-tenant workloads. Keep admission in the service that understands the
operation. The execution API accepts bounded bytes and signed claims. It exposes
no shell, path, environment, syscall, image-pull or Kubernetes controls.

Each participant has a separate role in enforcing isolation.

| Component | Authority and obligations |
| --- | --- |
| Gateway and requesting workload | Check live business authorization, resolve approved artifacts, minimize data, authenticate the exact request and validate the output. |
| Execution controller | Verify two independent MACs, own one journal, reserve a pre-provisioned class, check revocations and return a receipt only after a termination fence. |
| Operator and container runtime | Pin all images and configurations, isolate PID, mount and cgroup namespaces, enforce CPU, memory, process and scratch limits, configure transport and remove infrastructure credentials. |
| Per-container supervisor | Run as PID 1 with no capabilities. Hold the verified executable open, supervise exactly one direct child, discard scratch and attest idle before re-use. |
| Child | Consume one bounded request or the existing sealed stdio protocol. No authority keys, queue, object-store credentials, telemetry exporter or orchestration clients. Output remains untrusted. |

The service's domain owns the ledger and transition predicates. Its application
depends on persistence, revocation and provisioning ports. File storage, gRPC
and the per-container Unix socket are adapters. Static provisioning avoids
granting a pod create/delete rights, a Docker socket or cgroup write access.
A future gVisor or Kata class must supply lifecycle evidence from its runtime.
A future Monty adapter needs equivalent budgeting and isolation evidence for
its interpreter. Ray remains a separate scheduler and its distributed ownership
protocol still applies. No such backend is qualified by the native tests.

## Authority and data flow

1. Gateway admits the staging operation under the existing tenant, actor and
   object authorization. It verifies the complete immutable object before
   inspection. A Registry archive uses its package digest. ClamAV is still
   mandatory. The parser sees only MIME, NUL and bytes.
2. Document Compiler reuses the bearer capability, current template policy,
   `Use` decision and dedicated binding credential on the existing Gateway
   callback. Gateway checks exactly one input digest and issues a short-lived
   execution delegation only after authorization succeeds. The compiler
   verifies equality of the returned grant. Its normal lease, authorization
   and publication checks continue. The engine receives the rendered project
   only. Any data deliberately rendered into the document is visible to the
   engine. Treat the rendered bytes as confidential.
3. Vision and Scribe retain their correlated Start, Load, Execute and Destroy
   operations. Each native call encodes the four frames into one authenticated
   transcript for a fresh `sealed.v1` generation. Registry selection, GOL
   checks, projection, correlation and result validation stay in the host.
   The controller sees opaque bytes. The isolated launcher alone loads the
   approved OCI layout. Vision reserves before dispatch. It quarantines the
   local reservation when an interruption prevents confirmation. Scribe
   supervises a trusted Rust RPC client and confirms a remote GOL effect only
   after a verified receipt and successful client exit. Its semaphore accounts
   for local clients. Remote capacity stays with the controller.
4. `galadril.execution.v1.Execution/Run` authenticates a length-framed protobuf
   claim with purpose-separated HMAC-SHA256 tags using ring. The claim covers
   the service, tenant, random operation ID, authorization-record digest,
   profile, artifact and exact input SHA-256, three ceilings and expiry.
   Each workload receives only its own caller key. The controller and Gateway
   share the issuer key. The controller authenticates the result digest and
   actual allocation back to the caller. Neither MAC provides confidentiality.
   Use mesh mTLS in Kubernetes. Docker loopback is a trusted development
   transport shared by the API proxy workloads.
5. The execution service trusts issuance. It cannot itself interpret a GOL,
   SpiceDB, Cedar, Registry or document grant. It cannot independently establish
   that a service supplied the right tenant for its business object. The
   compiler is trusted to render the approved project. Compromise of the
   issuer or controller is outside the guarantee. No credential may be shared
   across caller identities or deployment epochs.

### Admission, cancellation and restart

The authenticated request is an upper bound. The controller picks the largest
available matching class in CPU, RAM, then scratch order. It never rounds a
class up above the signed demand. CPU is millicores of rate, RAM and scratch
are bytes. These figures include the slot supervisor. Charge separate capacity
for the controller, infrastructure and upstream services. The controller
limits concurrent reservations per service and tenant and counts all in-flight
and unreconciled reservations against the global vector. Each service can
queue up to two authenticated calls for at most one second, in arrival
order, before consuming a grant. The controller admits up to eight owners
including waiters and detached cleanup. A fresh authorization check and
the exclusive ledger transition follow each wait. Concurrency caps limit
monopolization but provide no weighted scheduling or starvation bound.
Independent controller journals cannot share a quota.

An exclusively locked directory holds an owner marker and an atomic,
fsynced journal. A fresh directory is trusted provisioning input. An owner
without its ledger, corrupt state or a conflicting active class prevents
startup. Commit the operation before dispatch and commit Running only once.
The lease retains the exact input digest, resource demand and expiration.
Changes between admission and dispatch fail, and the slot checks the input
digest again before creating a worker.
Retiring is an internal release transition. Release requires the exact lease
incarnation and positive evidence of reaping, no other cgroup members or
descendant cgroups and no remaining scratch entries. A successful response,
PID, deadline or closed socket alone is insufficient. A failure during
cleanup ends the supervisor. Recovery requires a new idle supervisor with
the same operator binding. The controller performs a fresh challenge before
serving and reconciles every durable reservation before accepting traffic.

Client disconnect, expiry or revocation drops the dispatch stream. An owned
task keeps capacity while the serial supervisor stops and waits for the child.
A failed five-second fence leaves the lease charged. Investigate the container
and workspace before restarting the controller. An uncertain journal write
disables further transitions. Never delete the journal to clear a reservation.
A lost disk, rollback of the complete volume or malicious runtime invalidates
the trust model. Fence all old workers and rotate the authority and caller
keys before provisioning a fresh journal.

Expiry is bounded to 120 seconds. The journal remembers up to 4096 unexpired
operations and rejects new operations when full. Revocation input is a JSON
array of 32-byte authorization digests, independently bounded to 1 MiB.
Observed digests are retained across restart even if a later snapshot omits
them. Exceeding 4096 distinct denials closes this authority epoch persistently.
A missing or invalid revocation file denies current checks. Publish cumulative
snapshots atomically. Checks occur before reservation and dispatch, every
200 ms during work and before returning output. Effective revocation latency
also includes propagation, file I/O and scheduling. ConfigMap propagation has
no application-level latency bound. No automatic feed from every authorization
system is installed by these manifests. Unobserved revocations, clock rollback
outside the durable watermark and decisions racing a dispatch require upstream
fencing and publication checks.

## Native controls and regression matrix

| Invariant | Upload inspector | Document compiler | Vision and Scribe launcher |
| --- | --- | --- | --- |
| Inherited descriptors | Fixed inherited writer retention. Require stdin pipe and pipe or null stdout. | Supervisor uses pipes. Reject regular-file stdin. | Keep exactly the sealed, close-on-exec descriptor until exec. Verify the resulting three descriptors. |
| Signals and process attributes | Reject ignored TERM, XCPU and XFSZ, clear blocked mask, disable dumps and core files. | Same checks plus a dedicated slot UID and a clean worker environment. | Same setup before exec. Linux may reset dumpability on successful exec. |
| Initialization race | Require a live expected parent and recheck after installing parent-death SIGKILL. | Same parent checks and canonical disjoint runtime and fresh work paths. | Same parent checks, verify bytes before sealing and transfer control only after confinement. |
| Actual syscall boundary | Default kill, stdin-only reads, no output or file access. | Default kill, bounded fcntl and ioctl operations, self-only read-only limit queries, public read-only runtime and private writable workspace. | Default EPERM, stdin and stdout only, execveat on the sealed FD with the approved flags. |
| Same UID | Gateway and the slot have separate PID and mount namespaces. | The slot has no API credentials or unrelated UID 1000 workloads. | Exec can change dumpability. Isolate other same-UID processes outside the PID namespace. |
| Limits and termination | 384 MiB address space, six CPU seconds, no files, three descriptors. | 1 GiB address space, 40/45 CPU seconds, 32 MiB per file, 64 descriptors. | 512 MiB address space, 30/35 CPU seconds, 64 descriptors, no file writes. |
| Partial installation | Refuse valid text when a hard limit prevents setup. | Refuse before producing a PDF under the same fault. | Never reach the static entrypoint under the same fault. |

The [original group test](https://app.buildbuddy.io/invocation/afff7018-ee7f-402f-ba83-e05be4bcde66)
produced a PDF even with an unrelated supplementary group. The
[shared identity check](https://app.buildbuddy.io/invocation/65fa6162-7552-43f6-879f-91315f68df06)
now rejects this job before rendering and passes the positive controls.

Every profile requires a single setup thread, no effective, permitted,
inheritable or ambient capabilities, no active tracer, non-root matching
real, effective, saved and filesystem IDs for each of UID and GID, no
supplementary group other than the primary GID, no-new-privileges and fully enforced Landlock ABI v3. mmap and mprotect
protection arguments exclude executable mappings. Process creation and new
network connections are denied. Absolute denial of all metadata observations,
timing or microarchitectural channels is outside this contract. The supervisor
and its one child share a container. Linux MAC, syscall filtering, rlimits
and cgroups do not protect against a kernel compromise.

Regression design draws on LTP [descriptor lifetime](https://github.com/linux-test-project/ltp/blob/master/testcases/kernel/syscalls/close_range/close_range01.c)
and [resource limit](https://github.com/linux-test-project/ltp/blob/master/testcases/kernel/syscalls/setrlimit/setrlimit01.c)
tests, Linux [Landlock filesystem selftests](https://github.com/torvalds/linux/blob/master/tools/testing/selftests/landlock/fs_test.c)
and [seccomp selftests](https://github.com/torvalds/linux/blob/master/tools/testing/selftests/seccomp/seccomp_bpf.c).
The [historical runc descriptor issue](https://nvd.nist.gov/vuln/detail/CVE-2024-21626)
informs the explicit cwd and descriptor checks. Only bounded application
regressions were exercised. Keep kernel-risk testing on disposable offline
VMs without credentials or host mounts. See the kernel contracts for
[Landlock](https://docs.kernel.org/userspace-api/landlock.html),
[seccomp](https://docs.kernel.org/userspace-api/seccomp_filter.html)
and [cgroup v2](https://docs.kernel.org/admin-guide/cgroup-v2.html).

## Provisioning a private pool

The native hosts require `GALADRIL_EXECUTION_ENDPOINT` and the credentials
for their role. Missing configuration, a failed connection or an invalid
receipt cannot select a local backend. The old compiler supervisor is linked
only by offline test fixtures. The scientific Local and Ray backends and
Scribe's Monty service have independent contracts.

Use the actual approved SHA-256 of each Linux executable, independent of the
OCI image digest. Set `REPOSITORY` to the absolute checkout path and enter
a private staging directory.

```sh
uv run --no-project "$REPOSITORY/infrastructure/kubernetes/execution/configure.py" \
    "$EXECUTION_HOME" "$INSPECTOR_SHA256" "$COMPILER_WORKER_SHA256" amd64
```

Choose a fresh output directory below the staging directory without symlinks
or parent traversal. The generator writes only public bindings for the
two deployment classes. The compiler profile uses the operator-installed
`/worker-root`, a 64 MiB private tmpfs, one GiB of cgroup memory, 500m CPU,
a 60-second wall limit and 16 MiB output. The verdict profile uses 512 MiB
and 500m CPU with zero output. The example allows one job per service and
tenant across two classes. Scale by adding separately provisioned slots and
sizing the ledger capacity and per-tenant limits. Do not duplicate the
controller with independent writable copies of state.

For each service generate a distinct 32-byte random binary key in the
deployment secret manager, plus an independent issuer key. No keys belong
in the configuration directory's public files, an image, a command line or
the worker environment.

| Mount at `/run/credentials` | Contents |
| --- | --- |
| Gateway | `authority`, `caller-gateway` |
| Document Compiler | `caller-document-compiler` |
| Control | `authority`, `caller-gateway`, `caller-document-compiler` |
| Slot and worker | No mount |

For Docker, overlay `infrastructure/docker/execution.yaml` after
`dashboard.yaml` and `document-compiler.yaml` with the document-compiler
profile enabled. Pin the control, verdict and workspace images from
`//services/execution:{control,verdict,workspace}` by digest. Provide the
separate issuer, compiler and controller directories shown above from the
secret manager. Provision `journal` as a durable private directory for UID
10001 and `sockets/{verdict,workspace}` for UID 1000 with group 1000 access.
Protect parent directories against other writers. The control process
shares the existing API proxy network namespace and binds only loopback.
Each slot has network mode none. Initialization of the compiler runtime
uses the existing offline bundle verification. No Docker API is mounted.

For Kubernetes, render `kubectl kustomize infrastructure/kubernetes-overlays/execution`.
The production overlay includes this layer above the document-compiler base. The trusted
initializers and read-only public worker volume move from the API to the
execution pod. The slots have private PID namespaces and separate cgroups,
with only the slot-specific socket shared with control. Pod networking and
the node kernel remain shared. Enforce the restricted pod security standard,
validate the existing waypoint, ambient strict mTLS and the
`execution-rpc` and `execution-transport` policies before opening admission.
The placeholders under `registry.invalid` prevent an unconfigured roll-out.
Use a trusted Linux node pool with private cgroup v2 views and a CSI volume
supporting ReadWriteOncePod, advisory locking, atomic rename and fsync.
Apply binary digest pins for the same architecture as the node pool.

- Supply the immutable ConfigMaps in `bindings.json` in their named namespaces.
  Provision the mutable `execution-revocations` ConfigMap in
  `document-compilation` from the current authoritative `revoked.json`.
  Only a new epoch can begin with an empty list.
- Project `execution-issuer` into Gateway in `galadril`. Project
  `execution-compiler` and `execution-controller` into the corresponding
  trusted containers in `document-compilation`. Keep the existing compiler
  binding key separate from these credentials.
- Configure a finite pod PID limit on the nodes and verify the actual cgroup
  limits and tmpfs size. No worker container gets a service account token.
  A pod replacement can leave files in an emptyDir on a container restart.
  Investigate and retire the whole affected pod if startup reports dirty
  scratch. Preserve the journal PVC through recovery.
- Inspect the `execution.run` span and `execution.finished` events. They contain
  a success flag and elapsed time. The event excludes the tenant, artifact,
  input, authorization, output and credentials. Missing telemetry is never
  evidence of termination.

### Provisioning a published sealed workload

The two-class configuration generator cannot infer a Registry publication.
Provision an additional dedicated slot for every reviewed service and artifact
combination. Never use a caller-supplied path. Build
`//services/execution:sealed` for the node architecture and record the
SHA-256 of `/isolated_plugin` separately from the OCI manifest digest.

1. Mount the approved OCI layout read-only at `/artifacts` in the slot.
   The runtime has `program` set to `/isolated_plugin`, `launcher_sha256` set
   to its 32 digest octets and an empty `environment`. The argument vector
   starts with `["--layout","/artifacts","--artifact-sha256","@ARTIFACT@","--parent-pid","@PARENT@","--"]`.
   Append the reviewed fixed arguments for that executable. A placeholder
   in a later position cannot replace the launcher's artifact or parent pin.
   Limit the execution to 120 seconds and 4,194,308 output bytes at most.
2. Provision the private socket and cgroup exactly as for verdict. Set the
   same slot record in the controller policy and the worker's runtime.
   Use a unique name, service `vision` or `scribe`, profile `sealed.v1`,
   manifest octets in `artifact`, no scratch, and CPU and RAM at or below
   the deployment demand. Budget aggregate capacity explicitly. Each
   additional caller needs its own key and mesh principal. The example
   Kubernetes policy allows only Gateway and Document Compiler until the
   operator authorizes those additional identities.
3. On the offline issuer supply a reviewed JSON object with exactly
   `service`, `tenant`, `artifact`, `authorization`, `cpu_millis`,
   `memory_bytes` and `expires_at_ms`. Both digests are arrays of 32 octets.
   Use the approved publication SHA-256 for `authorization`. Expiry is
   absolute Unix time in milliseconds, at most one day ahead. Mount only
   the authority file. Write the permit to a protected staging directory.

   ```sh
   /execution approve-sealed < reviewed-scope.json > permit.json
   ```

4. Mount the permit read-only and the service-specific `caller-vision` or
   `caller-scribe` key under `/run/credentials`. For Vision select
   [execution mode](vision_rust_worker.md) and restart the host on permit
   renewal. For Scribe configure the resolver with the exact tenant,
   publication and artifact. Scribe requires the fixed permit mount
   `/run/credentials/permit.json`. Its fixed demand is 1000 millicores and
   256 MiB. The packaged `/execution-client` accepts a bounded transcript
   over stdin. It never interprets or executes the supplied program.
5. The deployment permit is reusable within that scope. A fresh caller
   tag binds each operation ID, expiry and input digest. The host must
   enforce the current business decision on every invocation. Revoke a
   publication by durably adding its digest to the denial feed. A digest
   common to several tenants will deny all of them. A compromised host
   holding both its own valid permit and key can submit other inputs within
   that permit until revocation or expiry. Keep this trust boundary in the
   deployment review.

## Qualification record

The comparison starts at `dfec76292`. Characterization `39b80a3ed` kept the
original binaries. The [first run](https://app.buildbuddy.io/invocation/1217190d-5bb9-469e-8039-cb86578faa87)
detected the open writer in the inspector. The
[second negative run](https://app.buildbuddy.io/invocation/45475293-551a-4bef-9b03-a72a19de9e7a)
exercised inherited process state. The [shared matrix](https://app.buildbuddy.io/invocation/e1373a10-dc65-48f1-98aa-44296c6e824c)
uses the same workloads on Linux x86-64 with one warm-up and 25 measured
invocations per worker. Entries are before → after. CPU is mean child CPU.
RSS records the test process's child high-water mark across requests.

| Native workload | p50 ms | p95 ms | CPU ms | Peak RSS KiB | Runs/s |
| --- | ---: | ---: | ---: | ---: | ---: |
| 64 KiB inspection | 8.51 → 8.55 | 12.99 → 12.51 | 8.88 → 8.83 | 25520 → 25280 | 109.54 → 111.09 |
| Sealed launch and reap | 17.05 → 17.89 | 20.87 → 26.88 | 16.74 → 17.53 | 27732 → 27448 | 55.07 → 52.42 |
| Offline letter PDF | 1995.83 → 2007.68 | 2030.65 → 2089.99 | 1999.97 → 2017.02 | 200652 → 199944 | 0.499 → 0.495 |

The sealed p95 increased about 29%. Separate Firecracker runs and a small
sample cannot attribute that change to one control. The measurements exclude
gRPC, fsync, mesh and queuing costs. They do not establish production sizing.

The [dispatch regression](https://app.buildbuddy.io/invocation/ebb2e483-4e01-4363-a1d2-abe12db878fb)
first exposed an independent ledger check missing for changed budgets. The
[corrected run](https://app.buildbuddy.io/invocation/f2ae7318-da4e-4ca4-b3ef-71b2b5647f90)
passed six targets including live withdrawal of a running authorization and
denial after a revocation snapshot rollback and controller restart.

The [Docker integration run](https://app.buildbuddy.io/invocation/a06d3633-6e6d-4beb-b83b-92a92dd92524)
used the real private gRPC service, separate containers, the offline PDF worker,
the actual inspector and the sealed launcher with a static probe. The
[interruption run](https://app.buildbuddy.io/invocation/d7e1114c-8e80-4f20-889d-a433b20413dd)
exercises an occupied sealed slot, competing tenant, killed caller, controller
death and restart. k3s runs an isolated loopback qualification pod with
ephemeral credentials. This validates the Linux boundaries for verdict.
The complete Istio overlay, external identity issuers, CSI failover and
production traffic remain outside this test. The regular [caller suites](https://app.buildbuddy.io/invocation/c862fd1f-0886-4bd4-aaab-44b2c10c02d3)
and controller integration tests exercise separate boundaries. The
[upload test](https://app.buildbuddy.io/invocation/2d892937-7f8e-42d4-b475-6677796a2a9d)
checks a real authenticated transfer through Gateway, object storage, the
remote inspector and ClamAV. It stops each mandatory control independently,
checks refusal and repeats the successful transfer after recovery. The
[Vision integration test](https://app.buildbuddy.io/invocation/a0c2dd59-1309-4307-978c-e6c9c68ca486)
runs the production Rust adapter in a dedicated container with an ephemeral
permit, sends all four correlated operations to a sealed Signalprobe binary,
checks the two-word proposal and confirms that the host reservation drains.
The host has no issuer key or layout mount. The Scribe test runs the packaged
RPC client with a real resolver binary and rejects a different tenant.
The compiler callback and storage path, Registry-issued Vision publications
and a live Scribe GOL transfer still require joint qualification with the
deployment's own authority and publications.

### End-to-end RPC measurements

The [authenticated benchmark](https://app.buildbuddy.io/invocation/693a6687-da78-46ce-961e-d827796bb6a0)
uses one warm-up and 25 individually approved calls, a reused gRPC channel,
a fresh process per call, 500m CPU per slot and synchronous journal commits.
It includes signing, admission, execution, termination and receipt validation.
The two memory columns are Docker usage snapshots after the series. They do
not represent peak worker memory. These fixtures use different payloads and
CPU limits from the direct worker measurements.

| RPC | Input bytes | p50 ms | p95 ms | Calls/s | Slot MiB | Controller MiB |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Verdict | 65536 | 22.40 | 23.82 | 44.42 | 1.55 | 3.57 |
| Sealed PID probe | 4 | 29.62 | 61.60 | 25.32 | 1.45 | 3.22 |
| Workspace PDF | 248 | 4104.97 | 4284.27 | 0.243 | 4.83 | 4.48 |

A [pair of concurrent verdict calls](https://app.buildbuddy.io/invocation/b2b0d18e-43b2-4a19-96d1-55b2ff09f9db)
reproduced a spurious rejection during mixed uploads. The
[bounded FIFO run](https://app.buildbuddy.io/invocation/bb773850-2bf3-41c5-bd55-446483c6109c)
verifies both independent grants succeed with one slot, checks cancellation
and overflow, and retains rejection of excess sustained demand.

The [pipe regression](https://app.buildbuddy.io/invocation/a7416557-bcc6-4373-8ece-e60950d9a736)
reproduced a blocked input writer after output overflow. The
[corrected run](https://app.buildbuddy.io/invocation/141ddb65-021d-4eb5-ac24-6a3fa7aa1a26)
rejects excess output immediately and waits for child termination.
The [20 selected mutants](https://app.buildbuddy.io/invocation/0e376e66-f28b-4fa7-a043-edfbe0b7815f)
initially exposed five surviving mutations. Tests for expiry, saturation
and service boundaries [killed all 20](https://app.buildbuddy.io/invocation/b9b48712-77b5-429c-a96b-3ad7c82c0724).
This sample covers the selected reservation predicates only.

The [Linux verification run](https://app.buildbuddy.io/invocation/ba267d30-f624-45fc-a281-9cc302f15c38)
covers 15 Bazel targets plus strict Rust and API documentation checks.
The [scenario regression run](https://app.buildbuddy.io/invocation/6a48e3c8-95bd-4238-940d-bccb6dd1a86b)
publishes the live lab and methods pipelines. The Registry now accepts the
already validated ingestion contract on the isolated text source while
maintaining its single consumer and bounded effect set.

### Coverage and complexity

The [verified Bazel coverage run](https://app.buildbuddy.io/invocation/8e0e38d0-6662-459e-86d1-ad9a8efd5409)
passed all 458 targets in the repository coverage query, including cached
results. It used the shared coverage receipt and the standard CRAP gate
with warnings enabled. The production figures below count LCOV lines in
`services/execution/src`, including `main.rs`, omitting separate
`tests.rs` files and the inline test modules at the ends of files. The
full repository report keeps all tests and existing warnings.

| Production source | Covered lines | Instrumented lines | Coverage |
| --- | ---: | ---: | ---: |
| Domain | 373 | 378 | 98.68% |
| Application | 95 | 106 | 89.62% |
| Adapters | 423 | 532 | 79.51% |
| Bootstrap and process entry | 62 | 112 | 55.36% |
| Execution service | 953 | 1128 | 84.49% |

The same report measures functions in source files, including inline
tests, excluding separate `tests.rs` files. No measured function in these
three trees exceeded 30. The highest service scores include the entry
point, controller startup and container accept loop. The coverage run
cannot instrument the deployed containers or the post-confinement LLVM
profile writer. Test these paths separately with the Docker and k3s runs.
The Verus proof harness and standalone RPC client also have missing LCOV
points. Do not treat those as covered code.

| Source tree | Measured functions | Mean CRAP | Maximum CRAP |
| --- | ---: | ---: | ---: |
| Execution service | 95 | 6.01 | 30 |
| Native crate | 32 | 7.50 | 30 |
| Protocol crate | 43 | 2.77 | 20 |

Dryer at 0.8 reported four pairs in changed Rust and Python files.
Two are generated gRPC methods, one is a wall-clock conversion repeated
across the protocol and application boundary, and one is an existing pair
of Registry name validators with different alphabets and bounds.

### Reproduction

Run every Bazel command inside a BuildBuddy Linux amd64 remote runner with
the repository's CI configuration and a clean, identified checkout. Set
`--runner_exec_properties=EstimatedFreeDiskBytes=70GB` on the remote runner
for full-workspace jobs. Keep credentials outside the checkout.

```sh
bazel test --config=ci --config=ci-test --nocache_test_results \
  //services/execution:execution_test //services/execution:containers_test \
  //platform/execution/native:policy_test //platform/execution/protocol:authentication_test \
  //infrastructure/kubernetes:execution_test //infrastructure/kubernetes:execution_config_test \
  //machine-learning/scribe/tests:resource_process_test \
  //services/document-compiler:transport_test //services/gateway:gateway_test \
  //tests/architecture:execution_boundary_test //platform/vision/rust:worker_config_test
bazel test --config=ci --config=ci-test --nocache_test_results \
  //tests/e2e:scenario_lab_test //tests/e2e:scenario_methods_test \
  //tests/e2e:upload_browser_test //tests/e2e:execution_upload_test
bazel test --config=ci --config=ci-test --nocache_test_results --test_output=all \
  --test_env=GALADRIL_EXECUTION_BENCH=1 //services/execution:containers_test \
  //services/gateway/inspection:sandbox_test \
  //platform/vision/plugin_launcher:launcher_test //services/document-compiler:worker_engine_test \
  //services/document-compiler:supervisor_test //services/document-compiler:sandbox_policy_test
bash build/quality/collect-coverage.sh /tmp/galadril-coverage \
  --config=ci --config=ci-test --nobuild_runfile_links
bazel run --config=ci --config=ci-test //build/quality:check -- \
  crap --warn-high-crap --warn-missing-coverage \
  --artifact /tmp/galadril-coverage --output /tmp/galadril-coverage/crap.json
```

The bounded ELF mutation corpus covers truncation, program header kinds
and malformed offsets without executing arbitrary mutated bytes. The domain
tests use a wide integer oracle, every combination of exit flags, concurrent
reservations on real disk and cold journal restart. Verus
`0.2026.10.04.426d8b0` checks the same Rust predicates used in production.

```sh
verus services/execution/proofs/reservation.rs --no-cheating --compile -o /tmp/reservation-verified
```

The 25 verified obligations cover scalar limits, resource vectors including
zero scratch, tenant and service admission counts, unchanged request terms,
profile storage, wall time and output ceilings, scope and artifact equality, revocation, stale clocks,
saturation and phase transitions. They assume correct external identity
comparisons, serialization of state updates, distinct lease incarnations and
truthful supervisor evidence. They do not prove the crypto library, gRPC,
filesystem durability, ELF loader, BPF compilation, OS scheduling or the
distributed system.
