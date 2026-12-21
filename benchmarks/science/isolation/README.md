# Tenant isolation and workload interference

This package coordinates two previously authorized benchmark deployments.
It does not issue grants, deploy services, accept executable paths, or open
network listeners. The tenant drivers are trusted measurement adapters,
each bound to a single tenant and its credentials. The coordinator cannot
attest a driver, authenticate the platform on its behalf, or establish
production readiness from a socket transcript.

## Preconditions

Assign causRCA and CausalRivers to distinct authorized tenants on the same
Galadril installation. Record deployment and revision digests, hardware,
resource quotas, model and pipeline versions, input hashes, selection,
seed, cache state and clock sources in the private run ledger. Preserve
each dataset's frozen, role-filtered sequence across all scenarios. Both
drivers must support cancellation and own a separate temporary fixture
namespace. Never stop shared infrastructure or use production accounts.

Implement the [TenantPort](model.py) inside each trusted operator process.
The caller can use `await qualify(left, right, batches=4)` directly or
await `science.isolation.driver.serve(port, socket)` for each port under
supervision. Start both drivers with fresh socket names `left.sock` and
`right.sock` in a private directory owned by the operator with mode 0700.
Each socket handles one active session. Use short paths within the OS
socket limit. Keep the two credentials in separate protected contexts.
Socket directory ownership protects access from other local users. It
does not isolate mutually untrusted processes running as the same user.

After explicit qualification approval, build the executable with Bazel
and launch it from that directory. The binary writes a private JSON array
on success. Preserve stdout under restricted permissions. For example,
after setting the absolute executable path and the two provisioned IDs,

```sh
umask 077
"$CHALLENGE" --left "$MACHINE_TENANT" --right "$RIVER_TENANT" \
    --batches 4 --stagger 0.1 --timeout 60 > trial.json
```

The target is `//benchmarks/science/isolation:challenge`. Never publish the
raw report as telemetry. There are no credentials or labels in the CLI
protocol. The report includes tenant IDs and payload fingerprints.

## Driver obligations

1. Prepare both independent canaries before each workload. Both have the
   local identifier `science_shared` and the same random run ID, with a
   fresh independent 256-bit sentinel per tenant. Use a reserved probe
   stream and distinct secret-free records for the two tenants. Keep the
   probes outside training, scoring and latency samples. An idle tenant
   retains its fixture for real cross-tenant probes during solo trials.
2. Submit only the requested immutable batch through the authorized
   acquisition connector. Await confirmed Bronze, Vision, Silver, LI-ESKG,
   Amarth, Gold and Studio evidence. Correlate every stage to the same
   pinned deployment, account, input, and revision before returning a
   receipt. Preserve original evidence in the access-controlled ledger.
   Measure tenant-attributed CPU and queue time **increments** per batch
   and sampled peak resident bytes over the same interval. Never substitute
   process totals from a shared worker. Unavailable measurements must
   abort the trial.
3. On interruption stop only the designated worker after its first settled
   batch. Report the durable next offset. Resume using fresh authorization
   and report the recovered next offset before submitting more work.
   Both must equal one. This tests a settled boundary. Mid-batch crashes,
   duplicate side effects and revocation races require separate probes.
4. Inspect all ten scopes under real authority, including cache hits, lease
   and permit reuse, model reads, rendered Studio results and underlying
   API responses. Record **all** matched markers for that local ID. Confirm
   local success and authenticated denial for an independently addressed,
   existing peer object. Empty results, transport errors or missing probes
   are insufficient. Retain the protected evidence for each decision. Never
   echo the expected sentinel in place of observing it. Missing, stale,
   duplicate and cross-tenant evidence fails the entire challenge.
5. Clean up all owned fixtures and close sessions even on timeout or
   partial setup. The coordinator applies a separate timeout to each
   trial and its cleanup. Keep the driver's session deadline above the
   trial deadline. Terminate incomplete runs without interpreting partial
   output as success.

## Interpreting trials

The fixed order is left alone, right alone, simultaneous, each side late,
each side light and each side restarted. The light side submits only the
first batch. Every paired run requires measured overlap of in-flight client
requests, excluding idle gaps and restart pauses. Server concurrency needs
corroborating traces. At most one batch is outstanding per tenant. Each
side submits between 2 and 1024 batches in a full trial.

Effects compare row counts and payload digests against the corresponding
solo prefix. Throughput divides completed rows by wall time from the first
submission to final settlement, including restart pauses. Per-batch
latency uses nearest-rank p50, p95 and p99. Ratios divide concurrent values
by their solo counterparts. P95 ratios above one and throughput ratios
below one signal potential interference. They do not prove a specific
cause or any fairness guarantee. Single-batch percentiles coincide.
Repeat complete paired runs with reversed assignments and controlled warm
and cold caches, report dispersion and inspect resource, queue and
saturation evidence before attributing a noisy neighbor. Report data
isolation and performance effects independently.

## Targeted checks

```sh
bazel test --config=ci --config=ci-test \
    //benchmarks/science/isolation:test_isolation \
    //benchmarks/science/isolation:test_driver
```

The checks use synthetic peers, including actual local socket transport.
They exercise all schedules, cleanup, cursor mismatches, changed payloads,
no overlap, private directory ownership and corrupted boundary evidence.
They cannot qualify a service, dataset, tenant, or connector.
