# Private scientific acquisition lane

The [v1 contract](../../../benchmarks/CONTRACT.md) separates frozen
observations from evaluation data. This package implements the Gateway
side of a live lane. It cannot certify a deployment from Gateway health,
a mock process or offline predictions.

## CPU command scheduling

The scientific stack creates four partitions for `pipeline.commands.cpu.v1`
before ingress starts. This gives the two existing execution slots a choice
of independent partitions for the four tenant and step profiles. Publication
keys still select partitions. There is no dedicated partition per tenant or
step and two commands may hash to the same partition. The dispatcher admits
at most two deliveries including its inbox, serializes each partition and
checks the assignment epoch before acknowledging an offset. Local and Ray
use the same configuration. The resident limit, container resources, journal,
lease, GOL admission and handoff checks remain unchanged. Other command lanes
and the durable parity fixture retain their original ordering.

Use `SCIENCE_TIMING` on matched phases and row counts to compare time from
Bronze publication to graph settlement. This interval includes authorization
and I/O, so it cannot isolate CPU utilization. A one-hour operational run
retains the independent `within_quarter_hour` measurement on the same event.
It can include older evidence and cannot certify a fifteen-minute analysis.

## Disposable operational smoke

The [fixture provisioner](provision.py) runs only against the isolated E2E
stack. Use `gateway_scenario(tenant_aliases=("isolated_e2e_tenant",),
scientific_seed=seed)` in scientific mode with the reviewed worker seed.
It obtains two authenticated sessions for the same local uploader ID in
different tenants. SpiceDB bootstraps the fixture member and administrator
relationships. Revoking each administrator must remove its ability to
create an ontology while preserving the other tenant's access. The fixture
restores the relation and checks access again before publication.

The provisioner accepts only pinned operational GOL and pipeline bytes,
in the reviewed mutation order. The Gateway publishes a distinct ontology
per tenant and the same local pipeline ID, `observations`. Each session
must see its own deployed revision, active generation and four block
bindings. Both publications must pass before starting Vision. Any fixture
change requires review of both source and graph before updating the
SHA-256 commitments in `provision.py`. The unscored smoke uses one-second
buckets over fifteen minutes for both tenants. It does not evaluate the
river benchmark's fifteen-minute buckets over seven days.

### Run the disposable deployment

Use a private throwaway runner checkout. Stage only the approved pair
from the [projection procedure](../../../benchmarks/README.md) at the paths
below. No ZIP, annotation, official scorer, split manifest or credentials
belong in this checkout. Only two hash-pinned canonical files are admitted.
Missing or different data fails before starting containers.

```sh
mkdir -m 700 tests/e2e/scientific_inputs
cp "$work/machine.csv" "$work/river.csv" tests/e2e/scientific_inputs/
bazel test --config=ci --config=ci-test --config=release \
  --nocache_test_results --test_output=all \
  //tests/e2e:scientific_local //tests/e2e:scientific_ray
```

These manual targets each start one stack shared by both authenticated
tenants. They select JVM Intake and Rust Vision with either local inference
or managed CPU Ray. The source server, signed control connection and worker
key are confined to disposable volumes and loopback namespaces. The relay
transfers bytes between the worker and API proxy without terminating the
workload authentication protocol. No independent telemetry stack is needed.
Retain only bounded diagnostics and digests under the run's access policy.

### Check the window under load

The original 15-minute window ends at the closed bucket of the on-demand
command, after the whole batch has settled. Time spent in the pipeline can
therefore put the selected observation outside the window. Keep skipped
runs as failures. To test that limit in a new disposable stack, use the
same input projections and standard volume with a one-hour window.

```sh
bazel test --config=ci --config=release --config=ci-push --config=ci-benchmark \
  --nostamp --spawn_strategy=remote --strategy=TestRunner=remote \
  --noremote_local_fallback --disk_cache= --test_output=all \
  //tests/e2e:scientific_hour_local //tests/e2e:scientific_hour_ray
```

These targets have separate publication digests. Both keep every original
check, including the exact measurement in the actual signed run. The
`within_quarter_hour` field compares that event time with the same window
end minus 15 minutes. A false value demonstrates an exclusion at that
instant. It cannot determine the event time of another run or predict the
full analysis under a shorter lookback. No publication changes mid-run.

### Reproduce a resolution decision

Run the following manual targets separately with the same staged input files.
Use the first for a single cold write and the second for a cross-engine
comparison. The third preserves the original authority and requires four
exact initial write denials with correlated W3C traces.

```sh
bazel test --config=ci --config=ci-test --config=release \
  --nocache_test_results --test_output=all //tests/e2e:scientific_single
bazel test --config=ci --config=ci-test --config=release \
  --nocache_test_results --test_output=all //tests/e2e:scientific_compare
bazel test --config=ci --config=ci-test --config=release \
  --nocache_test_results --test_output=all //tests/e2e:scientific_denial
```

The single probe activates only the machine source. The comparison activates
one measurement per tenant at offset 42 using colliding source names. It
keeps the publisher, session subject, Registry, Gateway, SpiceDB, ingress,
acquisition workers and stored state in place. Only the Vision worker lanes
are replaced. Before another activation, check both pipeline revisions,
active GOL generations and the prior prototype revision. Each engine gets a
fresh delivery under a new source alias. The observation bytes must match.
The storage path, execution fence, receipts and command identity belong to
each delivery and must never be copied into a new one.

Follow the current issuer, generation, SHA-256, Bronze object, tenant,
pipeline revision and infer correlation. A pending retry cannot decide the
test. A terminal refusal needs the original occurrence from the handler
and the exact Gateway trace and span. Reject unknown or contradictory rule
labels. A matching denial is evidence of a refusal and fails the positive
test. It must leave the prototype catalogue unchanged.

A successful command must resolve one known identity matching the signed
prototype. The initial local write must create it. The identical Ray input
must resolve it without replacing it. The database witness reads binding
checks and revision metadata under row-level security. It cannot itself
validate a signature. The ordinary Gateway read path authenticates the
stored value before it can enter the candidate set. Wait for the correlated
sink and authorization outbox before replacing workers. A downstream failure
does not identify the authority that handled resolution.

### Full operational schedule

The non-scoring probe uses 16 contiguous rows per lane starting at absolute
offsets 42 (solo), 74 (concurrent), 93 (two-second stagger), 114 (asymmetric)
and 182 (recovery). The asymmetric machine batch contains 32 rows. During
the restart phase the river lane also receives 16 rows from 150 while the
machine acquisition JVM is stopped. Restart occurs between confirmed batches.
This does not test a crash in the middle of a commit. Each first machine
row contains numeric x59. The first 32 machine rows are categorical, and x0
has no finite value in the first 128 machine rows. The river target is x0.
This availability-driven choice applies only to the operational fixture.

The additional manual targets `//tests/e2e:scientific_pilot_local` and
`//tests/e2e:scientific_pilot_ray` follow the same schedule with two rows
per batch and four for the asymmetric machine batch. They retain the same
absolute offsets, admission, live controls, interruptions and browser checks.
They measure small-volume behavior. They cannot qualify standard-volume
performance or count as successful retries of an interrupted standard run.

Use the same local source ID in each paired phase. The first two original
rows at the same absolute index have distinct coordinates and content and
serve as natural sentinels. The harness compares every scalar, identity
binding and event coordinate. No canary enters a scored series. The
operator's 30-second budget applies across connection aliases and both
test and capture leases. Each source schedules a single delivery during
the experiment with a 24-hour repeat interval. Existing generations must
remain active during subsequent Vision, Amarth, Gateway and browser checks.
Suspension after Bronze would retire the source authority. Recheck each
active generation and published binding before cleanup at the current
Registry revision.

The database probe applies the actual application role in a read-only
transaction with no tenant predicate on the colliding source. It checks row
policies, the settled lease, absence of an outstanding capability, selection
budget and published ticket. Owner queries bracket each peer challenge.
A forbidden response demonstrates non-disclosure under that control, not
the reason for denial. The two Chromium sessions compare the exact private
dashboard and event projection with the authenticated Gateway evidence.

`SCIENCE_CAPTURE` times run from activation to the first observed publication
and to the verified analytical result. They include polling and exclude
setup, cooldown, Studio and cleanup. `SCIENCE_RESOURCES` records Docker
cgroup CPU deltas, throttling and sampled memory by role for each phase.
Ray shares Vision worker cgroups. Missing samples and resets invalidate
deltas. A passing run requires all assertions, including Studio and cleanup.
A single pair per load does not give a population P99 or a causal estimate
of noisy-neighbor interference. The separate operator protocol below
requires independent proofs for a stronger qualification.

## Provisioning two independent benchmark lanes

Use one isolated non-production installation. Provision two independent
identities, tenants, network namespaces and quota domains. Keep the same
pipeline ID, source ID, local entity IDs and selection alias where possible.
Use different opaque worker IDs and independent 32-byte keys. For each
tenant use the normal review and publication workflow on its own
[generated contract](../../../benchmarks/science/models/authoring.py).
Record the published revision and bind an independently reviewed model and
ontology. Confirm the group, filename, media type, retention, classification
and purpose with the operator. Authorize the test administrator explicitly.
The generic controller grants no privileges.

Create two `scientific.gateway.Deployment` values. Validate externally
supplied JSON using `Deployment.model_validate_json`. The two profiles below
illustrate the logical pins. Supply the published revisions and the actual
deployed catalog version. The defaults assume one MiB CSV captures every
30 seconds and one day of declared retention. Configure storage expiry
separately.

```python
from scientific.gateway import Deployment, policy


def lane(
    tenant: str,
    user: str,
    worker: str,
    ontology: str,
    revision: str,
    catalog: str,
) -> Deployment:
    return Deployment(
        tenant=tenant,
        user=user,
        worker=worker,
        ontology=ontology,
        revision=revision,
        catalog=catalog,
        connector="http",
        connection="feed",
        selection="batch",
        group="science",
        pipeline="observations",
        source="samples",
        symbol="Subject",
    )
```

1. Review `policy(left, right)` before mounting the aggregate JSON in the
   dedicated Gateway. Use the existing [Kubernetes deployment
   instructions](../../../infrastructure/kubernetes/acquisition/README.md)
   to bind both worker keys, identities, clients, TLS origins, network
   policies and storage. Never overwrite another installation's grants.
2. Run the [HTTP peer](../../../benchmarks/science/transport/peers.py) on
   the worker's dedicated loopback with an operator-pinned port and a
   fresh per-worker token. Give the worker the private JSON from
   `scientific.live.worker_profile(pin, endpoint, gateway_origin)` only by
   an immutable Secret. Keep credentials, generated files, labels, splits
   and evaluation graphs out of runfiles and reports. Mount the worker key
   separately in the same generation. Use the reviewed JVM Intake image
   with `--acquire` for the worker. The ordinary Intake consumer remains
   the sole Bronze engine. The HTTP helper does not qualify other readers.
3. Within a real [authenticated session](../authentication.py), compose
   `Controller(pin, gateway, login_user, token_claims)` using the existing
   [GatewayClient](../clients.py). Its endpoint, CA and identity fixtures
   must match this installation. A credential provider may reuse its own
   valid per-tenant session. Never swap tokens or depend on client claims
   alone. The stock debug Compose fixture has fixed tenant assumptions and
   no pair of provisioned acquisition workers.
4. Compose `LiveTenant(controller, operator, snapshot)` in each lane. The
   snapshot callable resolves a deterministic indexed projection prepared
   with `science.transport.chunks(..., envelope=True)`. The assessed reader
   receives only the frozen CSV bytes. Run `science.isolation.driver.serve`
   with a fresh socket under a private 0700 directory and invoke the
   [coordinator](../../../benchmarks/science/isolation/challenge.py).
   Budget enough time for the test lease, minimum interval, scheduling,
   settlement and cleanup. Obtain explicit approval before a long run.
5. The controller checks the published revision and ontology, then creates
   a collision-safe trial name shared across tenants. Each mutation uses
   the last observed registry revision. A separate probe runs before the
   first activation. A batch is suspended before replacing its snapshot.
   A changed generation, redacted specification or conflict fails closed.
   On an ambiguous response stop the affected worker, inspect the source
   under fresh authentication, retire only confirmed owned generations
   and let remaining leases expire. Never retry an uncertain write.

## Required independent operator evidence

The [Operator port](live.py) represents infrastructure privileges that a
Gateway administrator cannot implicitly exercise. Its implementation must
reset isolated fixtures, expose exactly one frozen snapshot per generation,
control the actual worker, recover a durable cursor, test scoped access,
and authenticate stage evidence. Supply it from a trusted deployment.
There is no permissive default. Place reserved sentinels in a separate
unscored control stream before the timed runs. Reject contamination and
require a separately authenticated denial for all ten isolation scopes.

For each batch collect one authenticated audit record per stage. Include
the tenant, trial, immutable revision, source generation, selection,
payload hash, batch ordinal and row count. The first input commitment is
the SHA-256 of the actual transport bytes. Link each later record to the
preceding output commitment. Hash the distinct original evidence for each
stage. For fan-out use an ordered manifest of all expected row identities,
rejecting extra or missing siblings. This is a dependency order for a
measurement, not an assertion about the order of every internal task.

| Stage | Required observation from the owning authority |
| --- | --- |
| Capture | Current lease and admitted inspected object with content digest |
| Bronze | Read and publish authorization, signed frame set and settled offset |
| Vision | Independent admission of matching frames and durable execution keys |
| Silver | Protected materialized observations and matching row coverage |
| LI-ESKG | Resolved identities, authorized graph writes and completed effects |
| Amarth | Authorized invocation over the frozen window and output commitment |
| Gold | Persisted analytical projection bound to those outputs |
| Studio | Fresh authenticated user session rendering that same projection |

Collect work-attributed CPU, peak RSS and queue time independently. Global
Prometheus totals cannot identify a tenant's resources. The collector must
retain protected evidence off the assessed engines and reject invalid
signatures, mixed scopes, stale revisions and unsupported stages before
constructing a proof. The [ledger](evidence.py) verifies binding and digest
continuity. It cannot establish the authenticity of arbitrary input hashes.
Gateway `ready` also covers an absent snapshot. Never infer an observation
or a causal result from it.

## Validation status

`bazel test --config=ci --config=ci-test //tests/e2e/scientific:test_live`
exercises offline controls. They reject missing or swapped stages, stale
pins, foreign sessions, worker reuse and false settlement despite a ready
probe. They exercise source retirement after refusal. No live deployment or
isolation claim follows from the offline tests.
Consult the [operational record](../../../benchmarks/OPERATIONS.md) for
independently observed results and open qualification limits.
