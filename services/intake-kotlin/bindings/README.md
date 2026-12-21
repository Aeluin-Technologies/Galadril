# Bronze process binding v1

The parent starts a fixed executable from the read-only workload directory.
Both processes share their trust boundary. Only anonymous stdin and stdout
pipes carry calls. There is no listener, service discovery address, JNI
handle, plugin callback or reusable signing endpoint. The child's Rust
dependencies include the [Bronze library](../../../platform/ingestion/bronze/README.md)
and [GOL](../../../platform/ontology/rust). Keep the canonical projection
decoder in [gol.rs](src/gol.rs) when moving the ontology dependency to an
independently versioned distribution.

## Frames

All integers are unsigned big-endian. Requests begin with ASCII `IB`, version
byte 1, one opcode and a four-byte body length. Replies echo the first four
bytes and insert a status byte before the length. The maximum body length is
1 MiB. A field consists of a four-byte length and its bytes. Text is strict
UTF-8. Malformed lengths, unexpected opcodes, trailing bytes, unknown status
codes and invalid UTF-8 invalidate the channel. Failed operations return
empty bodies. Status 1 denotes uncertainty. Status 2 means confirmed absence
or refusal on inspection or authorization. Status 3 identifies an invalid
batch at preparation. Status 0 carries the operation's success body.

| Code | Request | Success body and retained state |
| --- | --- | --- |
| 1 | No fields | Broker, group and notification topic after deployment validation |
| 12 | Two W3C fields | Empty. Replace the untrusted trace carrier and clear previous state |
| 2 | Raw notification | Four-byte count. Each slot is single-use, including invalid paths |
| 3 | Four-byte slot index | Tenant. Retain the immutable HEAD facts and fresh attempt identity |
| 4 | Read | Tenant, pipeline, revision and source. Keep Gateway's GOL binding and locator private |
| 8 | Resolve | The exact published coordinates from Registry |
| 9 | Prepare | Four-byte observation count. Retain all serialized frames or none |
| 5 | Publish | Matching grant coordinates. Reserve at most 32 subsequent signatures |
| 10 | Next | Four coordinates, topic, key, value, MAC, traceparent and tracestate. Consume one frame |
| 6, 7 | Rejected or published | Matching terminal receipt. Drop this attempt |
| 13, 14 | Settled or failed | Empty. Release all slots, close spans and record duration and outcome |
| 11 | Synthetic projection bytes | Empty. Available only in a distinct probe process with a cleared environment |

No request can supply an arbitrary file path, remote address, permission
token or bytes for signing. The Rust session can verify frame exhaustion.
Only the parent sees broker acknowledgments. Never issue completion on
exhaustion alone. A session break leaves every uncertain effect subject
to the journal and replay rules in the [wire contract](../../intake/WIRE.md).

## Ownership and cancellation

[MeasuredChannel](java/MeasuredChannel.java) times each data or permit
round trip using its fixed opcode and status. Parent resets, trace
completion and isolated probes do not count as operations. A failed
observer cannot change a reply or mask a transport error. Binding time
includes the waiting time for external calls. Frame transfer includes
signing and copying. Neither is an in-process JNI microbenchmark.
The [deployment parser](java/Deployment.java) admits a single lowercase
DNS host label and one of `development`, `test`, `staging` or `production`.
The child inherits no arbitrary OTLP headers or resource overrides.

[Pipe](java/Pipe.java) admits one outstanding call on one dedicated blocking
worker. It takes an owned copy of mutable request bytes. The parent owns
the returned arrays and hands them unchanged to the synchronous sender.
Rust owns decoded evidence, secret material and prepared buffers. Eviction,
terminal calls, a new object, settlement and process exit end the respective
lifetimes. No cross-language pointer survives a call. Managed byte arrays
and OS pipe buffers have no guaranteed zeroization.

A competing call fails closed. A probe call has five seconds and a service
call has 330 seconds, allowing for Gateway's bounded conflict retry schedule.
Cancellation and timeout close the session. Normal idle shutdown sends EOF
so Rust can finish the last trace before exporter shutdown. The supervisor
bounds draining and terminates an unresponsive child. A nonzero exit
after EOF fails shutdown, even if the last operation succeeded. Export
after a hard kill is best effort. A new lane must start a fresh admission
attempt.

Run `//services/intake-kotlin/bindings:bindings_test` and
`//services/intake-kotlin/bindings/java:channel_test` on BuildBuddy. The
[runtime checks](../runtime/smoke.sh) exercise two concurrent independent
process pairs per mode. The decoder tests cover foreign pins, malformed
frames and reset. The channel tests cover cancellation, contention, stuck
writes, EOF and ownership. These controls do not establish leak freedom
over an unbounded lifetime.
