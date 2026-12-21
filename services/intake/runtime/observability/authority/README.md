# Isolated Bronze admission peer

This test-only executable shares a loopback namespace with the Intake image.
The harness supplies the disposable workload key and RustFS bootstrap files under
`/fixture`. It must start once per fresh bucket and remain alive through worker
restart. The peer binds only the test bootstrap ports. It has no production target.

The fixture uploads 46 small CSV objects to the private RustFS bucket, remembers
the PUT validators, and compares each complete permit request with the synthetic
evidence. Every accepted read pins one attempt. A later reservation and receipt
must name that attempt. The two gRPC methods expose one tenant and one immutable
publication. The scripted projection exists only to exercise Intake's binding
validation against these coordinates.

| Object slot | Script |
| --- | --- |
| 0–39 | Two text observations per CSV. Slot 2 delays the read response by 1.5 seconds to build pressure. |
| 40–41 | Refuse the read with HTTP 204. |
| 42–43 | Grant a file with a valid first row and a truncated second row. Only a rejection receipt is accepted. |
| 44 | Return HTTP 503 on the first read. A new attempt can acquire a grant after restart. |
| 45 | Delay the refusal by seven seconds on every attempt. |

After `ready`, stdout carries only the slot, phase and Unix milliseconds for each
decision. The timestamp precedes any deliberate delay. A published receipt records
a worker assertion. The independent Kafka consumer checks the actual frames.

The peer does not run Gateway policy, exercise the Registry database, authorize
GOL execution or establish Vision's downstream acceptance. Use the corresponding
service tests for those claims. The scripted delays must be identified separately
in performance reports.
