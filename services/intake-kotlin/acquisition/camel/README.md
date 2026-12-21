# Leased Camel acquisition

One isolated worker deployment owns one tenant's profiles and credentials. Its supervisor owns a
single `Routes` instance and serializes work on a blocking worker thread. Camel provides routing
within that process. Workload identity, authorization, filesystem and egress isolation remain
external enforcement points.

## Runtime contract

1. Reconcile the Gateway's desired assignments. Call `remove` when an assignment disappears.
   A desired assignment without a token is inert. Dispatch only a fresh, currently valid lease.
2. On dispatch, `Routes` allocates one of 32 private integer slots. The only parameter of the
   `galadril-acquire` [route template](https://camel.apache.org/manual/route-template.html) is this
   slot. An unchanged revision reuses the consumer. A newer revision retires the prior consumer
   before installation. An older revision or a changed profile at the same revision fails closed.
3. The route calls a shared, code-defined
   [Kamelet](https://camel.apache.org/components/4.18.x/kamelet-component.html) through a fixed
   direct endpoint. The adapter uses the Camel Java DSL so that the installed template and its
   processor are defined together. Catalog entries supply discovery metadata only. Never accept
   route definitions, URI fragments, Kamelet locations or executable expressions from a job.
4. Only a one-use marker enters the exchange. The assignment, token, result and adapter failures
   stay on the calling thread. The Kamelet invokes the approved reader synchronously. An asynchronous
   hop or marker replay has no valid read capability. No Camel retries or upstream acknowledgments
   occur here.
5. The supervisor settles observations through Gateway. Empty reads and rejected observations have
   distinct outcomes. On uncertain teardown, discard the context. A fresh worker reconstructs its
   local slots from newly leased assignments. Gateway must fence stale leases across worker restarts
   and slot removal.

## Evidence

`//services/intake-kotlin/acquisition/api:api_test` checks assignment bounds, redaction and snapshot
ownership. `//services/intake-kotlin/acquisition/camel:routes_test` exercises the component on a JVM
`DefaultCamelContext`, including a full slot pool, route loss, component-route restart, revision
churn, cancellation and repeated teardown. Two contexts reuse a slot and source ID
with independent readers, profiles and route retirement. These tests use a synthetic reader. Quarkus augmentation,
native-image execution, live providers and replica failover require separate qualification.
