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

## Private scientific qualification

[QualificationSession](galadril_execution_adapter/qualification.py) drives one
operator-provisioned guest over dedicated pipes. It uses Vision's version 1
request and response records and the existing
[proposal binding](../../proposal_worker/README.md). A guest may implement
these records in any language. The host supplies every profile, entrypoint,
resource limit, capability ID, release version, publication and artifact pin.

| Environment | Owner and boundary |
| --- | --- |
| Development | The [test](tests/test_qualification.py) installs a fixture in the Python proposal worker and starts a [JavaScript guest](tests/square_guest.mjs) with the same input. It exercises transport and decisions with a controlled authority. Neither process proves confinement. |
| Qualification | A trusted supervisor verifies the approved image and publication, supplies a fresh isolated generation and dedicated bounded pipes, imposes physical CPU and memory limits and retains the reservation until it attests exit. Keep credentials, network access, host paths and tenant storage outside the guest. The caller implements the live authority, snapshot and quarantine ports. |
| Production execution | [Vision](../rust/src/remote_plugin.rs) uses the execution service and [sealed static binaries](../plugin_launcher/README.md). This adapter cannot register dynamic images there. Local and Ray retain their operator-installed scientific workers. Neither backend may import a plugin selected by a caller. |
| Publication | Registry owns the immutable publication and GOL projection. The effect owner verifies current authority, schema, destination and provenance before committing an immutable output. A private proposal or an artifact hash grants no permission. |

### Host protocol

Pass a frozen, independently approved `Scope`, an asyncio stream reader with
a 1 MiB limit, a private writer and an `Authority` to `QualificationSession`.
The deadline uses the host event loop's absolute monotonic clock. The input
digest covers the exact UTF-8 bytes supplied to `invoke`. The host parses these
bytes as one JSON value with unique keys and finite numbers, then serializes
that value inside the execution frame. Reusing the session is forbidden.

Use one LF-terminated UTF-8 JSON record per exchange, at most 1 MiB before LF.
The guest must flush each answer immediately. Requests and replies use
`version=1` and the same integer `id`. Other output must stay off stdout.

| ID | Operation | Expected outcome |
| --- | --- | --- |
| 1 | After `Authority.admit` accepts the reservation, send `start` with worker generation, profile and resources. | `ack` |
| 2 | Send `load` for `no-model`. | `ack` |
| 3 | Check `admit` again against the exact generation, live tenant grant, publication, GOL input and resource reservation. Only then send `execute` with entrypoint and input. | `result` containing a completed object proposal |
| 4 | Send `destroy` to the same worker, then close the request pipe after acknowledgement. | `ack` followed by EOF |

Example exchange at step 3, with illustrative pins:

```json
{"version":1,"id":3,"operation":{"type":"execute","worker":"generation-1","entrypoint":"square","input":{"plugin_binding":{"capability_id":"example.square","capability_version":"1.0.0","publication_sha256":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","artifact_sha256":"bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"},"data":{"value":6},"parameters":{}}}}
{"version":1,"id":3,"outcome":{"type":"result","output":{"type":"completed","output":{"proposal":{"square":36}}}}}
```

The trusted `Authority.release` receives the original scope and the serialized
proposal after EOF. Require the exact approved output projection, live release
permission, staged evidence where applicable and independent confirmation of
physical exit. A guest acknowledgement cannot establish physical exit.
The same-generation host must discard private staging after a refusal or
timeout, including partial results. A cancelled call propagates cancellation.
Quarantine unresolved generations. Never infer that a lost response permits
redispatch, releases resources or advances a ledger.

### Bulk input, results and checkpoint resume

The optional `artifact` field directly inside data or proposal is reserved.
Each direction supports one separately authorized snapshot per generation.
The descriptor has `role` (`input`, `result` or `checkpoint`), `format`
(`arrow_ipc`, `parquet` or `float64_le`), positive byte `size` up to 64 GiB
and lowercase hexadecimal `sha256`. Use a smaller workload quota when needed.
The trusted owner validates types, dimensions, schema and scientific metadata.
The adapter verifies byte count and identity and checks binary64 alignment.

* Input requires the exact descriptor in the scope and an `ArtifactChannel`.
  The snapshot port reauthorizes each range. The first pass hashes the entire
  input and records a digest per 1 MiB block. The second pass verifies each
  block again before writing it. This costs two reads and retains at most
  65,536 hashes. After receiving the execute frame, read exactly `size` bytes
  from the dedicated input pipe before replying. Do not wait for EOF.
* Output requires an independent `OutputLimit` and `OutputChannel`. Send the
  result frame, then exactly the declared bytes on the separate output pipe
  and close that pipe before waiting for destroy. The host stages consecutive
  offsets privately under the same tenant and generation. It verifies the
  digest and EOF before the final exchange. The stage must remain invisible
  until the owner performs a separately authorized commit.
* To resume, the owner must pin a verified immutable checkpoint in a new
  reservation and authorize reading it. The adapter supplies the verified
  bytes to the guest. Scientific continuation remains the guest's responsibility.
  This is separate from the [Gateway effect checkpoint](../science/README.md).

The qualification tests cover a 1,048,584-byte binary64 checkpoint in both
directions, stale and changed bytes, foreign scope, missing bindings,
revocation, deadlines, cancellation, bad frames and duplicate use. A live VM,
production artifact store, authenticated remote Ray placement, scientific
equivalence across engines and durable recovery require separate evidence.
