# Vision execution adapter

The private execution link uses bounded UTF-8 JSON records over stdin and
stdout. Each request carries protocol version 1 and a 64-bit correlation ID.
The bridge processes one control request at a time and reserves stdout for
responses. Rust submits work once with `begin_execution` and collects it with
`poll_execution` for every Ray pool size, including a single causal worker.
Independent actors can compute concurrently. A generation keeps its only
in-flight execution until it settles. A waiting caller can abandon its result
while the actor retains its reservation. Worker provisioning, retirement and
result polls still share the control link. Large scientific data should travel
between workers through a separately authorized data channel.

Vision assigns worker IDs, trusted profile IDs, model IDs and resource
reservations. The program that starts the bridge registers the profile
factories and the model and entrypoint bindings before opening the link.
Requests can select a registered profile. Worker implementations finish
native calls before returning and join owned work during drain.

## Ray 2.59

Managed mode starts a local Ray cluster. Distributed mode connects to an
explicit cluster address from trusted startup settings. Both use the public
Ray Core actor interfaces. Cluster operators provide Ray authentication, TLS,
and worker network isolation. Tenant authorization remains with Vision.

Ray receives logical CPU and RAM placement requests. A GPU profile requests
whole logical devices in multiples of 1,000 GPU milliunits. Operators must
advertise each exclusively assigned physical GPU or hardware-isolated MIG
instance once across the eligible Ray nodes. Operators own that mapping and
the runtime's physical memory limits. The bridge rejects fractional requests,
counts above Ray's per-node resource limit, and positive VRAM reservations.
Ray's device assignment provides logical placement and visibility. Physical
device isolation and a per-actor VRAM quota require separate runtime evidence.

Ray actors have no automatic restarts or task retries. Their single pending
call limit bounds work while an operation remains active. A
termination acknowledgement requires a serialized worker drain and a Ray
intentional exit report for the actor identity returned by that drain. The
pinned Ray 2.59 intentional-exit report identifies both the actor and its exit
type. An unavailable or differently identified report leaves the worker
reserved. An operator can retry termination.

| Scenario | Bridge state and response | Controller responsibility |
| --- | --- | --- |
| Startup waits for placement | The worker slot is reserved. Status can confirm readiness once the constructor completes. | Hold the lease and decide whether to wait or drain. |
| Load or execution returns a scientific error | The tracked actor remains reachable after the completed call. | Apply the operation's failure policy. |
| Load or execution outcome is unknown | The tracked worker is quarantined. | Hold the lease and reconcile the operation before retrying it. |
| Drain or actor exit is unconfirmed | The slot stays reserved. Destroy can be retried. | Hold capacity while termination is unresolved. |
| Actor exit is confirmed | Destroy acknowledges. Recent confirmed stops remain in bounded driver memory. | Persist the confirmation before releasing the lease. |
| Driver restarts | Unknown worker IDs yield unknown status. | Reconcile using durable leases and evidence from the prior execution backend. |

## Waiting, cancellation and durable effects

The single-slot controller previously waited inside a blocking `execute`.
In the instrumented restart after asymmetric load, the SDK reported a
wait timeout. Its configured 30-second wait was shorter than the
60-second computation budget. The driver lost its execution reference
and attempted to drain an actor whose only pending slot was still occupied.
The controller correctly refused to infer cessation. Neither a Gateway
denial nor a process crash is needed to reproduce this sequence.

The controller now separates three clocks.

- `--call-timeout-seconds` bounds individual SDK waits. Execution polling
  checks readiness without blocking. A `GetTimeoutError` leaves the same
  reference pending. Only a rejected submission can use the bounded
  pending-limit backoff. An accepted call is never resubmitted to retry a
  wait. The synchronous bridge operation still retains its reference on
  timeout for retirement.
- `execution_seconds` starts before submission. Queueing, actor startup and
  loading precede this window. Polling never extends it. A dropped caller or
  elapsed deadline revokes result delivery while the actor retains admission.
  No cancellation request establishes that native code stopped.
- `lifecycle_seconds` bounds each control exchange. After the execution
  deadline Rust may start settlement polls for one further lifecycle window.
  A poll already in progress keeps its own exchange timeout. This window
  grants no additional result eligibility.

| Evidence | Owner and action | Regression coverage |
| --- | --- | --- |
| SDK wait expires | Bridge returns pending and retains the reference. Rust retains the same ticket. | `test_bridge` exercises zero to four expirations. `test_managed_ray` runs a 21-second call with a 20-second SDK wait. |
| Cancellation requested | Supervisor discards the eventual payload and retains the reservation. | `process_test` drops a caller, checks bounded admission and lets another actor progress. |
| Execution settled after expiry | Rust reports `DeadlineSettled` after observing completion and checking journal ownership. The actor can become idle. | `process_test` varies the control and execution budgets independently. |
| Settlement unknown | A rejected poll, broken link or exhausted settlement window cannot release the generation. Reconciliation checks its identity and retains accepted drain and exit references. | `process_test`, `test_bridge` and `ray_runtime_journal_test` cover quarantine and recovery. |
| Durable causal receipt | Vision reads the lease-fenced effect journal even after reply loss. A committed effect can be recovered independently of actor retirement. The release path still requires GOL authorization. | `vision_test` checks refusal, prior commit, commit before reply loss and an absent receipt. `ledger_postgres_test` covers persisted fences. |

An actor reply alone cannot certify a durable effect. Without a committed
receipt, uncertain cessation still leaves the delivery unresolved. Neither
actor retirement nor a durable receipt authorizes a duplicate dispatch.

## Controller restart

The controller records a generation and unique creation nonce before starting
a recoverable actor. Ray keeps that named actor alive across driver exits.
Vision records the actor ID, originating Ray job and Ray cluster session
before sending scientific work.

A replacement driver can inspect a prepared generation through its reserved
name and creation nonce. It can retire an actor after confirming the recorded
identity. Retirement-only actor handles cannot accept scientific requests.
The definitive acknowledgement requires a native drain and the distinct
intentional exit report for that actor ID. Missing names, mismatches and
unavailable runtimes leave reservations in quarantine, including after a
managed cluster restart. A bounded driver-local cache supports acknowledgement
replay while that same driver retains the confirmed exit.

Smoke tests that do not use the journal create ordinary driver-owned actors.
Driver exit never substitutes for the required durable actor exit evidence.

## Checks

The deterministic contract suite uses fake actor handles to verify lifecycle,
quarantine, replay, and frame limits.

```sh
bazel test --lockfile_mode=error //platform/vision/execution_adapter/tests:test_bridge
```

The managed smoke test requires local loopback sockets and capacity for a Ray
cluster. It covers placement, model state, CPU execution and confirmed actor
exit. Run it explicitly in the intended environment.

```sh
bazel test --lockfile_mode=error //platform/vision/execution_adapter/tests:test_managed_ray
```
