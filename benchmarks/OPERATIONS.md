# Operational qualification record

## JVM acquisition reader evidence

The [projection commands](README.md) produce a 39,793-byte industrial batch
and a 6,320-byte river batch, each with 128 rows. Each result had the same
size and digest as the corresponding input. SHA-256 digests, in order, were
`88542a0e6c90910069471bd4ebbf82925bb3771602fb169bd737d2dbbbc1c946` and
`df907b768b14445235168ce3fc9f14a59dbaf0d9796c76fcd0f03c1f0f85c0c4`.
These are individual elapsed times around JVM Routes.acquire in milliseconds.
The unit includes client setup and slot installation. No distribution or
meaningful tail estimate follows from a single call per cell.

| Installed reader | Machine | Rivers | What the runner contacted |
| --- | ---: | ---: | --- |
| HTTP | 183.775 | 160.494 | Loopback bearer-authenticated fixture |
| aws2-s3 | 6.449 | 5.132 | Anonymous path-style GET fixture |
| paho-mqtt5 | 364.182 | 373.948 | Retained QoS 0 peer |
| SQL | 467.909 | 409.302 | PostgreSQL with pinned TLS and SCRAM |
| SFTP | 148.894 | 118.928 | OpenSSH chroot with pinned host key |
| Kafka | 123.608 | 128.215 | Single committed record in Redpanda |

The installed OPC UA collector accepts a single signed integer. The separate
88-byte snapshot for coolant experiment 22, run 1, event 29, x59, timestamp
0.0, value 0 took 173.284 ms with SHA-256
`6f2b230607ee311ce8ef69b6e9a964734104fa180abafe2fd9f81616adf8a8d1`.
A live industrial session, MQTT broker durability, S3 authentication, Native
Intake and production provider compatibility remain outside these experiments.

See the [reader invocation](https://app.buildbuddy.io/invocation/4f191b28-e2ae-405e-a187-a13c22edb7da)
and [disposable services](https://app.buildbuddy.io/invocation/65d37ffc-e857-4c42-92c3-e8ff55b4aaba).
The first PostgreSQL fixture failed before the read because the container's
database user could not read the certificate under a restrictive umask.
Correcting fixture ownership enabled both runs. The control client simulated
authority. No timings above include Gateway, Bronze, Vision or Studio.

## Vision resolution incident

The [initial deployment](https://app.buildbuddy.io/invocation/da8b34d4-5bc4-4f4b-b92a-4ccce813c2a2)
provisioned both tenants and started the acquisition workers. It did not
exercise resolution. A subsequent variant suspended the source after
publication. Its results cannot establish behavior under continuous source
authority. The retained reproducer keeps each generation active through
downstream checks.

The [paired attempt](https://app.buildbuddy.io/invocation/2f33d267-17af-4378-a5ad-6bafdfd90773)
ran two isolated stacks on the same 16-row machine projection starting at
offset 42. Each stack reached a terminal handler `access_denied` at
`resolve`. At teardown each ledger showed two completed and one running
`infer`, and one failed `resolve`. Neither report contained a correlated
failure event. An independent cleanup error obscured the original exception
when an unused validated peer was treated as active. Retirement now
rechecks the actual state, generation, spec and publication before revoking.
No retry of the failed operation is part of cleanup.

The original artifacts from [the test invocation](https://app.buildbuddy.io/invocation/4128e562-3593-4595-854b-ed805eaae7ed)
were archived separately before changing the deployment. These SHA-256
commitments refer to the unmodified files.

| Engine | Artifact | SHA-256 |
| --- | --- | --- |
| local | integration-performance.json | `e44772b5f1ab96b07c519b92cd6fb5a6f47b800871ca673434470cfd07c6e610` |
| local | test.log | `f9cc6ba663a4eb1ec0a9757315294244b88f7c28a13eb1f3c13325c20759a12f` |
| local | test.xml | `eb1021dcc34b63884e2fcfc014d032ec97e19b4596ae6bdb9bd0bbef6f3a0a18` |
| ray | integration-performance.json | `8eb5933ab4af192254a73f868690a441104987ec25816e164159a5ed001528d0` |
| ray | test.log | `36b57218c0819d0477d8013e489f1a53dbfee8d83e7653f6affb04ed9e89ed74` |
| ray | test.xml | `f0722c34899de5741f5527e5b689dadb455b5a0fc4e9d9de3c8b8174bcecb029` |

The original pair rules out a Ray-only failure for this symptom. It does
not isolate the dataset or reader, establish equivalent authority revisions
across stacks, or explain an earlier CSV failure. The historical CSV
attribution remains indeterminate. No deployment approval follows.

### What distinguishes the decisions

* The [resolution worker](../platform/vision/src/galadril_vision/identity/licorne.py)
  opens a source transfer to `identity_compute` for `identity_resolution`.
  [Prototype storage](../platform/vision/src/galadril_vision/connectors/postgres/vector.py)
  requests a separate write to `identity_state` for the same purpose.
  A transfer grant alone cannot grant that write.
* The [Gateway](../services/gateway/src/application/usecases/gol/host.rs)
  checks admission, worker scope, revision, block and generation before the
  effect. A fresh write has a proposal and no existing receipt. A read of
  stored state needs authenticated value provenance, target and producer
  checks, and dependency revalidation. A rejected invariant precedes
  issuance of any output receipt for that batch.
* [SpiceDB](../services/gateway/src/application/usecases/gol/spicedb.rs)
  uses fully consistent checks on the live path. The permission adapter
  requires a nonempty returned token for a grant. For a filtered candidate
  read the snapshot probe selects a revision and cannot grant a candidate.
  The subsequent checks require equality with that exact token. Independent
  live checks need not return identical tokens.
* The [authorization kernel](../platform/ontology/rust/src/authorization/decision.rs)
  checks sink eligibility, relationships, freshness and Cedar bindings
  before the write test. A generic Flow denial can occur at several sites.
  Only a correlated kernel decision distinguishes insufficient destination
  protection from a purpose restriction or a poisoned computation.

### One-row comparison on shared publications

The [first comparison](https://app.buildbuddy.io/invocation/a0b6fec2-3fc3-49d4-87bf-8502c6f7bdfd)
used one observation per tenant, offset 42. Each pair was activated
concurrently. Both deliveries had source generation 3 in each pass. The
test replaced only the Local Vision workers with managed Ray workers,
preserving Registry publications, Gateway, ingress and the acquisition
workers. Fresh aliases and deliveries avoid claiming an idempotent result
as a new execution.

| Input | Envelope SHA-256 on both engines | Local | Managed Ray |
| --- | --- | --- | --- |
| Machine | `c57526f36bfac427bb0efaa1e88dc948baa6b08ad914186a3ad73ad22601cbd4` | write_invariant Flow | write_invariant Flow |
| Rivers | `d3f1dc9df1b3d78819894567c3842f25adc3362ac52c6fd10138c506989bb9a9` | write_invariant Flow | write_invariant Flow |

Each of the four occurrences had one Gateway failure, one Vision handler
failure and one terminal result at attempt zero. No retry was scheduled.
The Gateway failure and its invariant decision shared a trace and span.
All four Vision handler/result pairs agreed on their own trace but differed
from Gateway. The join used the original occurrence from the stored failure.
The private report has SHA-256
`0f8cd8a8dc5349e83311faf813f35ec0f4f5cd62749a1ccaafe73a58a3fbb010`.

The Rust consumer extracted the Kafka parent. The handoff to Python
omitted trace context in both modes. The worker copied its ambient context
and the GOL client injected from that context. The new adapter carries only
W3C trace context alongside the invocation, outside the immutable command
and fence. The Python worker extracts against a fresh context for each
Runner call. Plugins, authorization data and receipts do not use the carrier.
The trace defect affects diagnosis. It is not evidence that the worker lost
its authenticated execution context.

### Decision and cause

The [instrumented comparison](https://app.buildbuddy.io/invocation/3cac4071-b412-4bf9-a37b-98f54b720c96)
preserved the original authority. Four exact occurrence and Gateway span
joins returned the same bounded evidence on the same input hashes.

```text
gateway write_invariant Flow WriteDown symbol identity_state fresh same_generation
```

This is the initial write of `IdentityPrototype` for `identity_resolution`,
under the pinned archive with the same active generation. The transfer to
`identity_compute` had already succeeded. No old receipt was supplied for
this fresh proposal. The failed check happens before signing its output.
There is no invalid receipt to replace or replay. It is the authenticated
input flow, carried into resolution by the execution lineage, that matters.

The [private test log](https://app.buildbuddy.io/invocation/8165f4af-b1e7-4824-b1ca-e92dbb4e668b)
has SHA-256 `c7a4de441a111f07d0a7e2efd66e2ad127eb1bdeed75c0925cf2dd8eb00d311c`.
The performance JSON has SHA-256
`6df3d87bc7e24ba81507199f862e01397c06d07e2da61e3514c2bc766edfa161`.
It retained four Gateway events and three complete triplets at teardown.
The per-delivery checks had already matched all four Gateway decisions.
The frozen snapshot alone cannot establish four complete traces.

The [isolated Local run](https://app.buildbuddy.io/invocation/09bdd360-c2c0-4dad-b43c-05d8eff400af)
used only the first machine row of that projection, under the original
authority. It returned the same seven labels after the Gateway issuer.
The catalogue was empty before and after the denial. Neither a concurrent
tenant nor a previously resolved candidate is necessary. Its private report
has SHA-256 `129b5a5c88c610e0b78ca53eaa439c459917e9fc249e3cc62a30640904488211`.
This run also predates the W3C correction.

### Did the calculation inherit unrelated restrictions?

The [compiled-profile test](https://app.buildbuddy.io/invocation/74235ef5-9d77-4490-b2be-1ddb8d86c4a1)
uses both actual GOL declarations and the original E2E authority.
It isolates the kernel predicate from the live authorization checks above.

| Evidence | Implication for the initial prototype |
| --- | --- |
| The operator classifies both source groups as Restricted, without compartments. The observer derives the embedding directly from that measurement. | The prototype depends on the restricted input even in isolation. |
| The original authority applies Public by default. Neither module has a floor. The compiled prototype write has no prerequisite routes. | With no prior value receipt there is no instance floor to raise the Public destination. |
| All compiled control flows in both modules are Public and the descriptors expose no policy fields. | No additional classification is required by these controls. |
| With a constant Restricted ceiling and Legal and Mailbox memberships the Public write succeeds before observing the input. It fails after observing Restricted. An uncompartmented Restricted destination succeeds in the same calculation. | Maximum clearance and unused memberships do not supply the current label in this test. |
| The cold catalogue has no previous candidate to read. The shared-state fallback applies to opaque causal state. The batch visibility join follows the failed invariant. | None of these mechanisms is necessary to explain this refusal. |

The decisive mismatch is between the approved acquisition profile and
the scientific storage profile. The [encoder](science/models/observer.py)
reads channel presence, numeric type and the arctangent of finite values
into the embedding. Removing the input restriction from this computation
would expose information about the measurement. These results do not prove that IFC has
minimal granularity for every pipeline. Reassess metadata reads, actual
candidate provenance, policy control dependencies and multi-effect joins
on their own evidence. Neither a clearance increase nor a change to the
no-write-down rule is warranted.

The correction adds Restricted floors only for `science.machine` and
`science.river` in a separately versioned disposable authority shared by
Registry and Gateway. It leaves source classification, other modules,
purposes, sinks, Cedar, relationship grants, receipt checks and production
configuration untouched. The test rejects an attempt to overwrite existing
module floors. The original authority remains available as a negative control.

### Resource cost of the original refusals

The first pair above sampled seven containers 27 times each over 26.509 s
Local and 27.367 s managed Ray. No missing frame or counter reset occurred.
Each cell lists CPU seconds, peak sampled cgroup memory in MiB and throttled
periods over total periods. These are failed activation windows, including
polling. Do not divide by 16 to estimate service latency or throughput.
The causal workers were running but had no completed causal command.

| Container | Local | Managed Ray |
| --- | ---: | ---: |
| Machine acquisition | 0.406 / 150.3 / 0 of 140 | 0.441 / 156.9 / 0 of 133 |
| River acquisition | 0.330 / 140.3 / 0 of 111 | 0.336 / 141.1 / 0 of 127 |
| Intake | 0.720 / 247.6 / 0 of 177 | 0.656 / 237.3 / 0 of 175 |
| Vision ingress | 0.348 / 18.2 / 0 of 258 | 0.332 / 18.4 / 0 of 253 |
| Vision worker | 5.523 / 247.5 / 3 of 253 | 5.480 / 952.9 / 0 of 273 |
| Command worker | 3.993 / 127.8 / 2 of 253 | 5.580 / 900.5 / 0 of 273 |
| Causal worker | 0.251 / 5.2 / 0 of 244 | 2.236 / 776.8 / 0 of 273 |

The largest observed difference concerns memory in the three supervised
worker containers. An individual cgroup peak includes worker processes,
children and cache. Peaks have no common timestamp. Neither load isolation
nor a performance ranking can be inferred from these aborted windows.

## Resolution controls and the first graph write

The [unchanged authority](https://app.buildbuddy.io/invocation/5089fd3e-d669-478c-9833-b85ffa1dc433)
rejected all four initial writes after the W3C change. Each refusal matched
the exact rule, the original ledger occurrence and a common trace across
Gateway, Vision handler and Vision terminal result with no scheduled retry.
Each tenant's catalogue remained empty. These assertions ran while the
Collector was available. Successful test teardown omitted the raw events.
The [test log](https://app.buildbuddy.io/invocation/5860aa6c-a065-4e14-9838-dbf500a5f72f)
has SHA-256 `f7cfdb3c7aa4800d1e3358978c432ecf407f0710a03cd0b50734c117e2506e03`.

With the R module floors described in the [flow audit](IFC.md), the
[first one-row probe](https://app.buildbuddy.io/invocation/18f2835a-1fc4-41c4-ab70-25bdda4ce873)
observed one completed inference, one completed resolution and one failed
sink in its diagnostic ledger. The original controller aborted the peer
when that sink failed. It could not establish a paired comparison. The
new controller records each terminal sink failure separately, waits for
the outbox and fails the comparison after collecting independent results.
It never resubmits a denied operation. A pending retry is not terminal.

The two broader challenges with observer 1.0.0 both stopped on the first
machine capture. Each failure was joined to the original Gateway span at
`write_proposal_validation`. Neither snapshot includes the exporter's
reason. The counts at teardown are a partial ledger, not throughput.

| Run | Completed infer / resolve / sink | Other rows at teardown | Performance JSON SHA-256 |
| --- | --- | --- | --- |
| [First probe](https://app.buildbuddy.io/invocation/e3777db1-5a8c-46bf-b046-1bf7238b6be7) | 1 / 1 / 0 | 1 failed sink | `ec676150c1da1dfd4315850657e5b7cdaa8985cc4d46b13e650a678c97da7d6d` |
| [Local](https://app.buildbuddy.io/invocation/349071bf-ba4e-406d-a3db-ae2d86f03bb3) | 6 / 2 / 0 | 1 failed resolve, 1 failed sink | `11ee2142bf4fc37f8fdc04acbee528f909dbf7b086cc42b894f6c09aadaab846` |
| [Managed Ray](https://app.buildbuddy.io/invocation/aedb557a-c383-4826-9038-e1567dff0d83) | 5 / 2 / 0 | 1 running infer, 1 running resolve, 1 failed sink | `f2b59a0ad6275a10f3a0b14452bd05863988fab8a79c3f3124f5ea08baa5da2e` |

The additional Local resolve row lacks a correlated decision and a retained
retry flag. Its cause and terminal status cannot be inferred from this
aggregate. Do not assign the other occurrence's cause to it.

### Representing the event index

The first effect is a write of `Measurement` to `eskg` for `persistence`.
The [observer](science/models/observer.py) originally supplied a number for
`sample_index`. Vision passes the business event through unchanged.
[Gateway](../services/gateway/src/application/usecases/gol/host.rs) selects
`IntegerEncoding::DecimalStrings` for worker proposals. Even an index that
fits exactly in a JSON number violates this wire contract. The three
structural projections use a [separate decimal encoder](../platform/vision/src/galadril_vision/common/eskg.py).
The Subject proposal carries only a string.

The [Rust experiment](https://app.buildbuddy.io/invocation/727a261c-f9c2-492e-81a6-c9727abb34f8)
used a scoped test reader for metadata with the actual GOL compiler,
registered mappings and worker export options. It exercised both generated
modules. JSON numbers 0, 42 and the maximum u64 all returned `InvalidJson`.
Their exact decimal strings passed. Negative, signed, padded, fractional,
exponential and overflowing strings failed. The same target checks the
original and protected profiles and the configured destination purposes.
It passed the Rust engineering build. The reader models a permission
provider for schema description only. It cannot grant an actual write.

Observer 1.0.1 changes the event proposal at its source. Input CSV,
transport index, GOL u64, event coordinates, scalar values, embeddings,
ingress classification, ceilings, sink purposes and authorizations remain
unchanged. [Targeted checks](https://app.buildbuddy.io/invocation/502c6ba9-708d-43d9-aefa-38cdb2ff63a7)
also cover canonical decoding, both observers, receipt tests and the
allowlisted Gateway decision join.

### Controlled reproduction on the original JSON representation

The [unchanged observer 1.0.0 run](https://app.buildbuddy.io/invocation/c3c85585-ecf8-4f69-b44d-eca24f81bd6f)
used the protected modules and the same two single-row inputs. Local created
both prototypes and managed Ray reused them without changing either
revision. Each sink failed separately. Four exact Gateway occurrence and
span joins returned the following decision.

```text
gateway write_proposal_validation InvalidJson
```

The [test log](https://app.buildbuddy.io/invocation/b76af878-a34c-4c21-9f3b-6b72a8e4ab17)
has SHA-256 `b91f3cd7f7643881084e6aa021b9431261b6894994ead1f4daa6ffa22dada7e5`.
The private performance report has SHA-256
`38b3b3a80182f516545646cfbcdfc984d91128fac66a93e6bc800e1119fd2082`.
It retained four complete triplets, each one Gateway failure, one Vision
handler failure and one Vision terminal result with a common occurrence
and trace. The execution ledger summary covers the default tenant only.

The raw denial code deliberately hides which field failed. Attribution to
`Measurement.sample_index` follows from the first effect's construction,
the compiled schema test and the paired live correction below. Invalid
JSON here means a value outside the generated schema. The document was
syntactically valid. Validation failed before signing graph receipts.
No change to the GOL engine, destination floor, role, purpose, relationship
or consistency requirement intervened between these trials. They used
separate fresh stacks with the same reviewed publication inputs. Within
each stack the Local and Ray passes retained the same publications.

### Positive two-tenant control

The [observer 1.0.1 comparison](https://app.buildbuddy.io/invocation/b12b4bd7-892f-4e49-8834-90aa39d24a46)
passed in 616.1 seconds of Bazel test time including fixture setup. Both
tenants ran concurrently in each pass. The original observation hashes in
the one-row table matched on both engines. Acquisition generation was 3
for all four submissions. The test rechecked each tenant's own immutable
publication and active GOL generation across the worker switch. It used
new authorized deliveries, distinct command fences and separate receipts.

| Operation | Machine | Rivers |
| --- | --- | --- |
| Local on empty catalogue | Created, sink settled | Created, sink settled |
| Managed Ray on the same catalogue | Same revision, sink settled | Same revision, sink settled |

The [test log](https://app.buildbuddy.io/invocation/43b31530-7273-47bd-b62e-14dbe811b46d)
has SHA-256 `bccb63aaf8a7ddd3ed8aed5cd39bde655ebd1dac83011962bd8103e4c7faf1aa`.
The probe required a single known identity bound to a nonempty receipt
and matching prototype value, a completed sink and an empty authorization
outbox. Application-role row policies protected the catalogue and lease
checks. Signed reads pass through the live Gateway. A SQL nonempty check
alone would not authenticate a receipt. This order exercises a Local
cold write and Ray reuse. It does not measure a cold Ray write on an
otherwise identical fresh catalogue, a reverse switch or independent
validation of every graph value. Those four outcomes alone say nothing
about discovery, forecasting, noisy neighbors or Studio.

The [post-correction refusal control](https://app.buildbuddy.io/invocation/614612bc-f4b7-47ad-b349-8a91ca590bbf)
restored the original disposable authority in a fresh stack with observer
1.0.1. All four initial prototype writes still failed with the exact
`WriteDown` decision and the same two input digests. Both catalogues
remained empty. Each occurrence met the three-event W3C assertion. Its
[test log](https://app.buildbuddy.io/invocation/2d24a724-f0d8-4a98-ba00-e8e9fd806fb9)
has SHA-256 `2b3d4fe8fd8694d98badf72a597cc0e199e1e1c5e479917edb88bdbcb0b31b60`.

## Background admission and UTC rollover

In the [first wider managed Ray run after correcting the proposal](https://app.buildbuddy.io/invocation/a684809f-9f94-49bd-824e-48b39ec5bc7d)
the machine lane completed 16 inferences, 16 resolutions, 16 sink writes
and a discovery command. Its Bronze observation took 6.893 s and the
verified analytical result 293.667 s from activation. There were 16
identity bindings and one observation in the selected entity's analysis
window, with zero causal links. This exercises the actual Amarth path.
One observation provides no basis for evaluating discovery accuracy.

The independent river activation failed at resolution. Its observed window
was 144.761 s. Gateway returned `access_denied` at `admission` close to
17:00 UTC. The [archived report](https://app.buildbuddy.io/invocation/b500e2c6-a6fb-480a-875f-1b68d0398f3d)
has SHA-256 `8ea4d70d46787292d058efa8908ff2daaeb22498da6106f0cdabb9e18df3f81b`.
Its aggregate SQL diagnostic only covered the machine lane. It cannot
determine the number of river records completed. Two Gateway events without
Vision triplets were present at teardown. An occurrence and span join
identified the phase. The old phase included several guards and did not
capture the exact request time. The 900-second worker lifetime exceeds
this capture window. There is no proof of an incomplete permit or of an
IFC write refusal here. A clock transition is plausible and unproven for
this specific occurrence.

A [separate regression](https://app.buildbuddy.io/invocation/a1bff3c6-80f4-4228-a65c-34728583cc84)
demonstrated a deterministic admission defect. After observing Restricted
information, a request for the identical resumed command differed only
in server hour. The old [checkpoint owner selection](../services/gateway/src/application/usecases/gol/host/checkpoint.rs)
discarded the existing admission. A new owner could not establish the
continuity of that calculation. The same full-context comparison in
[worker verification](../services/gateway/src/application/usecases/gol/host.rs)
could reject an effect before reaching the policy for its target.

[Journal authentication](../services/gateway/src/application/ports/upload_policy.rs)
commits the stable input facts. The clock is a dynamic policy input.
[Background restoration](../services/gateway/src/application/usecases/gol/host/delivery.rs)
still checks the hash, discards interactive MFA and obtains the current
server hour. The comparison normalizes only the clock after validation.
It retains equality on every other field, including identifiers outside the
journal hash. The existing owner, taint, dependency set, expiration, lease,
fence, checkpoint and permit rules are preserved. Live checks receive
refreshed context. Both [tenant Cedar](../services/gateway/src/application/usecases/authorization.rs)
and [GOL Cedar](../services/gateway/src/application/usecases/gol/snapshot.rs)
already consult server time independently. No time-based permission is cached.

[Gateway regression and engineering checks](https://app.buildbuddy.io/invocation/88c7f263-5e3c-4c19-9637-66b1f3566bef)
passed after the correction. Tests cover every valid hour, invalid clocks,
MFA, changes to identifiers, device, role and region, continued ownership
with Restricted input, structural denial and a Cedar window closing at 17 UTC.
They exercise a transition to midnight independently of wall time.

### Other observed timeouts

Three CI incidents have separate evidence. Durations below come from Bazel
target timings and the aggregate reports written before teardown. They
bound a time window and do not timestamp a particular access decision.

| Target and original run | Evidence at collection | SHA-256 of integration-performance.json |
| --- | --- | --- |
| [Decision discovery on #221](https://app.buildbuddy.io/invocation/4ab5d4b1-b621-42e3-a853-297b2ee97a80) | Started 16:52:39 UTC. No pipeline step recorded, no pending grants, one Gateway worker refusal. The wait for the first isolated signed event expired. | `cf4ff1ee681b9343f7072ec1b10c8dae88dfcbfab3d14e571c944b9ec82a47be` |
| [Conditional contrast on #221](https://app.buildbuddy.io/invocation/4ab5d4b1-b621-42e3-a853-297b2ee97a80) | Started 15:44:37 UTC. All 38 inferences, resolutions and sinks completed. No pending grants. The causal handler failed with an occurrence matching one of two Gateway worker refusals. | `4ed89d95ee1f9aa5407d7e85288a0e6678fab363d445fa3cf89896bd7613a456` |
| [Conditional contrast on #222](https://app.buildbuddy.io/invocation/41542c05-c317-4bbe-95c3-177eabe1a769) | Started 15:45:44 UTC. 21 inference and resolution steps completed, 20 sink steps completed, 20 entity rows, no pending grants, one Gateway worker refusal. | `e3df51677550cb47a06cbeb7c370c0e9c03d3a62a5b7d986af3fb8939b07d9f6` |

All three reports are from 2026-12-21. The stalls and the causal handler
failure fell near UTC hour boundaries. None supplies the exact guard for
its `access_denied` event. An empty outbox at teardown cannot establish past
grant timing. These observations are compatible with the clock defect.
They prove neither that particular guard nor an IFC violation. No timeout,
cohort size, expected signature, disposition, access rule or tenant
boundary was changed for the three reruns.

[Checks on #221](https://app.buildbuddy.io/invocation/cdb0cf49-1625-4e61-8ad6-5d9290794384)
and [checks on #222](https://app.buildbuddy.io/invocation/0f6eba4d-191f-4ee8-b0cc-58ae8dea1324)
each passed eight Gateway, permission, receipt and telemetry targets plus the
Rust engineering build. [Decision discovery](https://app.buildbuddy.io/invocation/33393c44-8f9a-4d92-ad16-6f7343a4c1a0)
passed on #221 in 906.3 s. [Conditional contrast](https://app.buildbuddy.io/invocation/d7ad7705-d4df-42f3-8a0e-846c3b8ad74d)
passed on #222 in 1,395.0 s. These durations include fixture setup and
teardown. They are distinct from the original application wait budgets.

The [third rerun](https://app.buildbuddy.io/invocation/80b06334-dd15-4ec5-aa17-023a77bba7eb)
on the parent branch failed at observation 16 after the clock correction.
The report (SHA-256
`238dcb73b2289096e63494411f9332e138c0d56a2edf2d3f2028d263975699ba`)
records 16 resolutions, 15 sink completions, no pending grants and one
Gateway refusal without a matching occurrence at the stalled step.
This stall occurred away from rollover. The deterministic clock regression
does not explain every timeout. The remaining cause is unresolved.

## Two-volume operational runs

The [procedure](../tests/e2e/scientific/README.md) fixes the publications,
absolute offsets, admission budgets, source generations and all assertions.
The pilot uses 2 rows per batch and 4 for the asymmetric machine batch.
Standard volume uses 16 and 32. The two volumes consist of 24 and 192
rows respectively, with 11 deliveries each. Each mode has a separate
deployment. The single-row comparison above is the stronger control for
identical live publications within one deployment.

### First pilot pair

The [Local](https://app.buildbuddy.io/invocation/72d596ed-8115-44ad-b28a-1adabcda5436)
and [managed Ray](https://app.buildbuddy.io/invocation/08b279fd-170e-4d83-9e8f-6504a8026943)
tests failed in the first Studio session. Each completed both solo phases,
concurrent, staggered, asymmetric, interrupted and recovered captures.
The ordered phase, side, offset, row count and SHA-256 commitments matched
between the engines after pairing by phase and side. Each database had
12 completed inferences, 12 resolutions and 12 sink writes per tenant,
with 5 machine and 6 river discovery commands. Each machine batch had one
distinct identity per row. Each river batch had one identity across its
rows. This operational model does not resolve stations individually.
The independent [station study](science/geography/README.md) evaluates
that question separately.

| Batch | Local machine / river (s) | Managed Ray machine / river (s) |
| --- | ---: | ---: |
| Solo | 102.15 / 67.78 | 90.85 / 60.93 |
| Concurrent | 88.42 / 130.17 | 90.34 / 114.53 |
| Staggered | 99.15 / 121.28 | 101.83 / 122.43 |
| Asymmetric | 197.64 / 229.33 | 167.01 / 189.37 |
| Machine stopped | — / 86.81 | — / 78.86 |
| Recovery | 136.55 / 159.06 | 110.73 / 136.83 |

The rows give activation to verified analytics. Across 11 heterogeneous
batches, mean / median / maximum to Bronze was 7.148 / 7.128 / 9.141 s
on Local and 7.140 / 7.205 / 8.525 s on Ray. The corresponding totals
were 128.939 / 121.277 / 229.328 s and 114.882 / 110.732 / 189.365 s.
The selected river entity had 4 observations and 3 links during simultaneous
activation and 6 observations and 3 links during staggered activation on
both engines. All other captures returned zero links. Receipt time matters.
At restart the same river projection yielded 8 observations in the Local
window and 10 on Ray. Machine recovery yielded 3 and 4 respectively.
The operational time windows preclude interpreting agreement on the
other counts as a scientific equivalence result.

Each resource cell gives summed CPU seconds, highest sampled MiB and
throttled periods over total periods across the six uninterrupted phases.
The two acquisition JVMs are separate from Intake. During the seventh
phase the stopped JVM missed 84 samples on Local and 77 on Ray, with one
counter reset each. That phase is excluded from all sums in this table.

| Cgroup | Local | Managed Ray |
| --- | ---: | ---: |
| Acquisition, machine | 8.71 / 158.4 / 1 of 3860 | 6.35 / 165.6 / 0 of 3203 |
| Acquisition, river | 8.69 / 151.8 / 2 of 3776 | 5.72 / 149.6 / 0 of 3148 |
| Intake | 12.12 / 252.3 / 0 of 5243 | 8.82 / 247.3 / 0 of 4360 |
| Vision ingress | 8.67 / 18.5 / 0 of 7589 | 7.91 / 18.2 / 1 of 6718 |
| Vision worker | 54.62 / 236.8 / 20 of 7579 | 86.46 / 954.4 / 12 of 7172 |
| Command worker | 104.76 / 260.4 / 43 of 7681 | 145.23 / 1001.4 / 23 of 7171 |
| Causal worker | 141.24 / 467.6 / 28 of 7573 | 164.21 / 1319.0 / 11 of 7171 |

The river lane slowed during paired runs on both engines. Offsets, clocks,
state size, scheduling and work differed. These observations cannot isolate
a noisy-neighbor effect or establish a population P99. Ray processes share
the worker cgroups. No per-tenant attribution follows from their totals.

The first authenticated browser saw the correct account, source, pinned
private dashboard and event projection. Chromium reported the exact header
`14.59 · Event count · count` on both engines. The assertion omitted the
count unit from the [pivot](../front/dashboard/app/components/Analytics/Visualization/Matrix.vue).
Both browser failure contexts have SHA-256
`0e206f1780f3663715086c117e850101d16cbb59f88819e7a5434a2772613883`.
The [corrected check](../tests/e2e/dashboard/scientific-live.spec.ts)
requires the entire column heading and the value on the corresponding
measurement button, so a grand total of one cannot pass for the cell.
Neither original run reached the second browser session.

### Standard volume and the analysis window

[Local](https://app.buildbuddy.io/invocation/48da0327-5092-45f2-ae1b-2faa173cc7b3)
failed after 2,414.7 s of Bazel test time. The retained test log has SHA-256
`e3d9769b10d9f39c119c69ca1b06cde2c0e66f2808c291fa45de251c2265c7f1`.
The two solo batches reached analytics in 381.222 and 336.186 s.
During concurrent delivery the river lane completed in 784.179 s. The
machine causal run persisted a skipped outcome. Both tenants had 32
completed inferences, resolutions and sinks and two completed discovery
commands. Completion of a command alone cannot confirm a usable analysis.

The paired phase lasted 964.193 s. The [command](../tests/e2e/scientific/outcomes.py)
selects the first measurement after settlement of the entire batch.
The [runner](../platform/vision/src/galadril_vision/causal/runner.py)
can skip an empty slice. The entity target and lack of a partition filter
narrow the possible causes. A cache hit would retain a successful persisted
run. The elapsed time exceeds the configured 900 s, but the original
evidence lacks the exact event timestamp relative to the closed bucket.
It cannot prove which measurement aged out.

The ordinary Remote Runner stopped [an earlier Local run](https://app.buildbuddy.io/invocation/1dc7e4ea-8883-49dd-89e0-d045bd69af1c)
and [a later Ray run](https://app.buildbuddy.io/invocation/1e358561-8f63-47f3-98c4-d27ecf9601af)
at its one-hour limit. Neither supplies a completed test verdict.
For the next pair a dedicated Bazel client submits Linux actions to
BuildBuddy directly. The client uses Bazel 9.3.0, release mode, the
repository's CI platform and benchmark configuration, remote test execution,
no local execution fallback and no local action disk cache. On the macOS
coordinator the Maven repository JVM uses Linux amd64 target properties
during dependency preparation. Artifact checksums remain enforced.

The additional one-hour publications change the analysis lookback and
corresponding Amarth window for both tenants. They retain one-second
buckets, the two datasets, activation order, permissions, timeouts and
signed scope checks. These are separate experiments. A new measurement
compares the selected timestamp to the last 900 s of its own run. It
does not reconstruct a previous failure. [Targeted checks](https://app.buildbuddy.io/invocation/7d64751b-a2f3-458c-8b24-0e0d1aff94e7)
covered the window contract, both release targets and the supporting tests.

### Completed pilots

[Local](https://app.buildbuddy.io/invocation/e5c00816-0d57-45b8-ac3b-86f3d5267067)
and [managed Ray](https://app.buildbuddy.io/invocation/84a70fc1-638f-418a-ab7e-cf768fd38e73)
both passed after the Studio assertion correction. Each test completed
both authenticated Chromium sessions, the isolation challenges, the
interruption and recovery, and teardown. The [comparison](science/operations/README.md)
confirmed all eleven matching deliveries and 24 rows per engine. The
[comparison checks](https://app.buildbuddy.io/invocation/3667a1e4-4bf4-4dd5-b7c3-68adc1108b0f)
also passed. These results cover the pilot volume only.

| Engine | Verified test.log SHA-256 |
| --- | --- |
| Local | `fdef526cd9f5a5ac8969ec48a24cb8bf4e6913a7f8baa97e82271dd39c3e528d` |
| Ray | `bc196a43979b800e9f08a2643f64f0ab5eca83c366844d44dee42f51b1302101` |

### Standard volume with the original 15-minute window

The [direct Bazel run](https://app.buildbuddy.io/invocation/d89f88e3-167c-4dc3-9d7a-64a5eea30b5a)
produced two failed test logs. Ray verified 48 of 192 rows through analytics
before the concurrent phase failed. Local verified 80 before the staggered
phase failed. In both cases the river lane lacked a verified result in the
failing phase and Amarth reported a skipped run. Neither reached Studio.
The counts include only complete captures, irrespective of how many other
rows reached storage. The client disconnected before the final aggregate
verdict. The individual Bazel test logs contain both failures.

### Standard volume with the one-hour publication

The [combined invocation](https://app.buildbuddy.io/invocation/7b936edf-2985-4314-98b8-fcad2ece69b8)
ended as interrupted. The retained Local test log (SHA-256
`43b8fccc1e6888254d826962f44961578f925200258627566e9c2d1000799118`)
records a passing pytest result, eleven verified batches covering all
192 rows and both Chromium sessions. The machine asymmetric and river
recovery selections were outside the last 900 seconds of their respective
windows. This proves exclusion at those two instants only.

The [separate Ray test](https://app.buildbuddy.io/invocation/5854c5c3-babb-4a97-9bf4-1c7e917c9b8f)
failed during asymmetric delivery. Six batches covering 96 rows had
verified analytics. At teardown, all 80 machine and 64 river rows had
completed inference, resolution and sink. Both lanes had three completed
discovery commands. A fourth river command remained running. Docker
could no longer execute a request inside the causal worker. This was
before the planned acquisition restart. The worker missed 795 samples
in this phase. Its sampled peak cannot exclude a transient memory spike.

The retained diagnostic (SHA-256
`91fbeea5cb15c198feb024efefb8e4d174caeb8b82bfceb495593c3a553d20fd`)
contains one Gateway access denial without a matching Vision occurrence.
It lacks the exit code, OOM flag, final process error and preparation
state. The unacknowledged command can fail before sealing a checkpoint.
An error during publication after durable completion would leave that
execution completed. The retained evidence cannot identify the failed
guard, establish that this denial terminated the process or attribute
the interruption to Ray itself.

[Targeted supervision checks](https://app.buildbuddy.io/invocation/3bb3888b-24bd-410b-a64c-41eaddddd4aa)
passed the Ray journal, process, worker lifecycle and PostgreSQL ledger
targets. Five selected Vision tests covered lost leases, refusal to retry
denials or uncertain sends, release recovery after commit, discovery replay
and terminal causal failure receipts. They do not prove container recovery
in the live schedule.

[Diagnostic tests and Python CI](https://app.buildbuddy.io/invocation/0706d48a-7343-4e70-aa55-e5ae95105b8f)
passed after review. Failed phases now distinguish Docker inspection
failure, an explicit OOM flag and exit status. Only exit 1 can contribute
an allowlisted terminal Rust error. SQL records whether an effect committed
and whether an admission was staged. A unique Gateway refusal may be
classified on its own span without a Vision event. This alone cannot tie
it to a particular execution. No access policy or retry condition changed.

### Independent GitHub run with the one-hour publication

[GitHub Actions](https://github.com/Aeluin-Technologies/Galadril/actions/runs/51077978978)
used the pinned BuildBuddy input bytes after Zenodo returned HTTP 403 to
the hosted runner. Both projection sizes and SHA-256 digests matched.
The [Ray action](https://app.buildbuddy.io/invocation/c4b7bcc8-6bcb-428f-813b-c1bfebeab4da)
completed asymmetric load, reaching 144 verified rows. The next river
discovery failed during the acquisition restart phase. All 160 submitted
rows had completed the sink. The causal container was running at collection.
The pipeline persisted an access denial during the handler. Two Gateway
denials were retained. No unique causal attribution follows from the count.

The original probe discarded the persisted occurrence when reducing the
failure to a safe message. A [regression test](https://app.buildbuddy.io/invocation/ff68f8f8-8a3c-4aeb-8c94-4db6d16e23b7)
demonstrated this loss. The probe now retains an explicit occurrence for
the exact scoped command and applies the same span correlation used at
the graph boundary. It never prints that identifier. This change cannot
reconstruct missing evidence from prior runs.

### Completed standard Ray schedule

[Managed Ray](https://app.buildbuddy.io/invocation/825558d9-48d3-49be-813a-b5837a05e3e4)
passed with the one-hour publication after the previous Bazel transport
interruption. The authenticated action log has SHA-256
`40a252c6aec45953eccc1518eb085a59caa923249139c9c267dcbd568de4e700`.
The [comparison](science/operations/README.md) against the retained Local
log accepted all eleven deliveries, matching generation, offset, row
count, byte count and SHA-256 for each tenant lane and phase. Each engine
verified 192 rows through analytics and both authenticated Studio sessions.
The tests exercised the owner and peer challenges, asymmetric delivery,
acquisition stop and recovery. No causal container restart was injected.
This confirms that the full schedule can pass. The earlier worker loss
remains unexplained and the passing run cannot establish a fix.

### Independent restart failures

[GitHub attempt 2](https://github.com/Aeluin-Technologies/Galadril/actions/runs/51103128237/attempts/2)
and the [targeted restart](https://app.buildbuddy.io/invocation/328689ac-3765-45f6-b6da-e8b61b1f8611)
both completed four generation 3 river captures. Offsets 42, 74, 93 and
114 each contributed 16 observations with identical SHA-256 digests in
both runs. The discovery windows contained 16, 32, 48 and 64 observations.
The targeted probe retained only ten machine rows. It reproduced the river
history and interruption, with a different total load and timing.

* [GitHub Ray action](https://app.buildbuddy.io/invocation/66ceae09-bf68-4f0d-9b84-938f6dee5ec7)
  failed after 4,368.43 s. It verified 144 of 192 observations. All 160
  submitted rows reached the sink. The scoped river discovery occurrence
  matched Gateway's `provenance_budget` refusal in the handler. That guard
  counted distinct retained obligations beyond 4,096. The trace gives no
  exact cardinality. The causal worker remained running with 288 samples
  and zero misses. The denial count alone cannot identify the responsible
  guard in other runs.
* The 90-row probe verified 74 rows. With machine acquisition stopped, the
  next 16 river rows reached the sink. Discovery was submitted and remained
  pending. The command was running without a staged or committed result.
  The SDK logged `execute get_timeout`, then `other pending_limit` on
  retirement. Rust reported execution unavailable and termination failure.
  The causal worker exited with code 1 and unconfirmed cessation after
  476 samples and two misses. There was no matching Gateway refusal.
  The outer runner lost its reporting path before the action finished.
  The action log records a test failure at 3,731.91 s independently of that
  infrastructure limit. See the [supervision contract](../platform/vision/execution_adapter/README.md).

The retained action log and structured report were verified against the
execution cache. SHA-256 identifiers follow in log then report order.

| Execution | Test log | integration-performance.json |
| --- | --- | --- |
| GitHub attempt 2 | `ddbe04d2e936fe531316fec1d302c90773b8cda73d5f7f3660d2c461141973d5` | `635415cf252bbcb7c89bb4d3b2ed282c6693cd247883a4d54d98c18c21e5b943` |
| Targeted restart | `eeb29e07c8ea878d34f34404c412e96984dba4f405954c775de875d56c2ee4e5` | `8fb3a73c84eac6a24dd9b654b66eea5da66fec8be718b731b8d50538ec2d2214` |

### Independent correction checks

The [Gateway regression](https://app.buildbuddy.io/invocation/79397eb1-e115-4a9e-8fda-610cacb29aee)
failed on the old signer with 5,857 distinct inputs. The
[corrected tests](https://app.buildbuddy.io/invocation/8d986b3c-c695-434f-9515-b9ff664c33f7)
recovered both write and handoff histories. [Capacity checks](https://app.buildbuddy.io/invocation/4e4d260c-59b5-4ad9-9e8d-03a74d9b8005)
also cover repeated refusal and admission invalidation.

The [Ray regression](https://app.buildbuddy.io/invocation/59e54f65-1f0e-430e-aabf-6d36bdc2fe5c)
exposed premature drain and lost progress after SDK timeout. The
[corrected tests](https://app.buildbuddy.io/invocation/9c7842c5-9af2-482a-9643-50ed1385d7ac)
cover journal recovery and negative authorization cases.
[Bridge and managed Ray tests](https://app.buildbuddy.io/invocation/c555b120-49df-4c0e-a50a-87aa2522fd9c)
cover retained retirement references and a real 21-second operation with a
20-second SDK wait and a single submission.

The [instrumented receipt test](https://app.buildbuddy.io/invocation/e65f78de-1498-4961-8638-7c9498faf061)
used the deterministic [study_inputs fixture](../services/gateway/tests/gol_receipts.rs)
with 71 obligations per synthetic row, one tenant and one verifier. It
measured 51 consecutive calls to `ReceiptSigner::verify` on each issued
token in a single BuildBuddy CI test process. Nearest-rank times include
authentication, inflation, deserialization, set reconstruction and value
binding. They exclude live IAM, Cedar, SpiceDB, object storage and network
time. Signed bytes include unpadded base64, separator and tag.

| Rows | Obligations | JSON bytes | Compressed bytes | Signed bytes | Verify p50 / p95 / p99 ms |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 57 | 4,047 | 74,287 | 21,100 | 28,178 | 5.315 / 6.448 / 12.350 |
| 58 | 4,118 | 59,493 | 21,170 | 28,271 | 4.320 / 4.528 / 5.075 |
| 80 | 5,680 | 80,899 | 28,533 | 38,088 | 6.152 / 7.080 / 8.677 |
| 96 | 6,816 | 96,467 | 34,064 | 45,463 | 7.964 / 11.589 / 11.697 |

The first row uses the old grouped representation. The other three use
the [inline graph](../docs/src/architecture/gol-runtime-effects.md#bounded-provenance-graphs).
The 160-row synthetic closure still fails issuance at the byte boundary.
Distinct input entropy, lineage and field selections affect size.
A receipt round trip does not exercise live revocation. The following run exercises the corrected Ray path.

### Post-correction Ray qualification

[GitHub Actions 51396631381](https://github.com/Aeluin-Technologies/Galadril/actions/runs/51396631381)
passed on the first attempt in 2 h 01 min 57 s. Commit `86ab33396`
uses the application code of `b68ad9964` with only the CI trigger and
Ray matrix selection changed. The one-hour Amarth window covered 96
observations per tenant. Analytics verified 192/192 through seven phases.
Studio and teardown passed. The asymmetric phase verified 32 machine and
16 river rows. During the machine acquisition interruption all 16 river
rows passed discovery. Recovery verified another 16 rows per tenant.
The causal worker had zero missed samples in every phase.

The [BuildBuddy action](https://app.buildbuddy.io/invocation/e56b8f7b-619c-4ebf-8330-ae71fd7b11e6)
produced the following SHA-256 digests.

* Test log `7e4bb2568eb28d51efe8342806fad0bd6b6fab67ed8d02b27eea17ea64b93a0e`
* Structured report `2fbf07c313cb8ef919b8f5dada6ed1d2cfb25cbc3b8069fca83b2a7262889c56`

This run interrupted acquisition. It did not inject a causal worker crash
or repeat Local. One successful schedule cannot establish a recurrence
rate or lift the production freeze.
