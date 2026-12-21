# Read-only web acquisition

[Web](Web.java) fetches one representation using the Java 21 HTTP client.
The approved operator profile supplies the entire authority and path. The
Gateway assignment must have a lease and match the profile driver. The
worker resolves connection and selection locally. The Gateway still owns
lease enforcement and admission. No observation goes directly to Kafka.

| Driver | Operation | Limits |
| --- | --- | --- |
| `http` | HTTP/1.1 GET of the exact profile path | Require 200 and a complete identity representation. No redirects, partial responses, proxy, cookies or decompression. |
| `rest` | Fixed read-only REST resource over the same GET transport | No user parameters, pagination, writes or automatic discovery. |
| `openapi` | Read a GET operation provisioned from an operator-reviewed API contract | No runtime specification parsing, generated client, dynamic server selection or reference traversal. |
| `websocket` | Open one RFC 6455 connection and collect the first complete text or binary message | No subscription commands, replay cursor, application acknowledgements or continuous streaming. Abort the socket at completion or failure. |

Use TLS except for literal `127.0.0.1` in an isolated simulator or private
workload. The JDK performs certificate and hostname verification. Retain
the platform trust policy. Restrict DNS and network egress independently
to the approved upstream. The hostname check alone cannot pin resolved
addresses. Never put unrelated local services in the same network namespace.
Use only a scoped read-only bearer credential or anonymous access. Disable
JDK wire logging. Any driver reusing `Web.get` owns its content checks.

One monotonic deadline covers asynchronous connection, response and
fragment receipt. Body demand is sequential. Count bytes before buffering
each fragment and use the exact bytes for the source-scoped digest. Apply
container limits separately for TLS buffers, headers, DNS and client
threads. Empty snapshots, HTTP 204, 304 and 404 yield absence. Uncertain
transport errors are retryable. Only a complete snapshot reaches the normal
Gateway capture path. Identical samples may repeat across leases.

## Verification

Run `bazel test --config=ci --config=ci-test --nocache_test_results //services/intake-kotlin/acquisition/web:all`
on BuildBuddy. The JVM tests exercise a real JDK client against local
protocol simulators and a reactive subscriber fixture. They check quota
boundaries, operator credentials, fixed paths, fragmentation and failures.
No live provider, production trust chain, sustained load, native executable
or downstream ingestion is qualified by these tests.

See [HTTP semantics](https://www.rfc-editor.org/rfc/rfc9110),
[WebSocket framing](https://www.rfc-editor.org/rfc/rfc6455) and
[Java 21 HttpClient](https://docs.oracle.com/en/java/javase/21/docs/api/java.net.http/java/net/http/HttpClient.html).
