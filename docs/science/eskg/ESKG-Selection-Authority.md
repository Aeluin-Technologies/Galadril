# Selection authority for ESKG and scientific inputs

Review draft 2. Normative requirements for a shared Rust value contract.
No service, wire format, policy engine or new GOL declaration is implied.
Source basis is ESKG D1 1d4757d0b, D2 c4da511d0, D3 0b3eccaa1 and
GOL 0.3.0 aebe92f93. These requirements extend their preconditions.

[Fei et al., Selection Integrity for LLM Graph Memory, §§V and IX](https://arxiv.org/html/2606.12290v2)
motivate separating who writes content from who may alter graph selection.
Their own-records restriction still admits effects on outgoing mass.
Here a readable contribution, including one attached to the writer's own
record, requires independent authority to affect each selected operation.
An admitted contributor may legitimately change winners. The guarantee
covers exclusion of unauthorized influence, not stability under all writes.

## Objects and ownership

The neutral library MUST distinguish untrusted proposals, authenticated
immutable evidence and operation-scoped admitted uses. Only a trusted
owner port may establish authentication and live approval. A public
constructor checking shape, a caller-supplied digest or a deserialized
receipt MUST NOT confer either. Bind the following typed records.

* Principal binds tenant, authenticated actor, delegated workload and
  delegation revision, producer owner, installation, plugin release and
  artifact, workspace and ledger. Writer is the principal responsible for
  the original contribution. Preserve every contributing writer and root
  through extraction, resubmission, summarization, merges and inferred
  links. The executing service and consumer are separate principals.
  Require a trusted issuer's binding to canonical bytes, writer set,
  operation and original publication revision. A model-generated link
  inherits all influencing inputs, including training or configuration
  dependencies where applicable. Unknown attribution blocks use.
* Context binds authenticated requester and consumer, exact operation ID
  and version, action, purpose, destination, input partition, record cut,
  time predicate, mandatory universe, approved profile, model, query or
  study revision, selector revisions, deterministic tape commitment and
  effective policy bindings. Bind operation ID to one canonical request.
  Reject conflicting reuse. Keep private epochs out of public keys.
* Site binds writer set, canonical original contribution, exact affected
  resource and revision, consuming operation and stage, action, value or
  control role, position, evidence roots, route and payload commitment.
  The affected resource may be an admitted selector, run slot or study
  window. Reserve a typed immutable target before computation rather than
  referencing an output digest that depends on its own inputs.
* Approval binds a trusted authority and decision revision, subject,
  writer, full context, exact site, validity and revocation domain,
  permitted action, purpose, route, target revision and ceilings. Require
  a complete matching decision for every implicated writer and owner.
  Never combine the writer from one approval with the target from another.
  Independently authorize reading, writing, influencing and releasing.
  No ambient permission follows from tenancy, ownership or installation.

## Site identity and coverage

Canonicalize at the trusted boundary using the pinned schema and codec.
Include explicit variant tags, length-delimited fields, exact case-sensitive
identifiers, ordered endpoints and dedicated ordinals. Sort sets by typed
canonical bytes and reject duplicate keys, aliases with conflicting
bindings, unknown variants, nonfinite weights and lossy mappings. Use a
single canonical zero for permitted zero weights. Preserve original terms
and exact resolutions. Deny an unrepresentable site before computation.

| Use | Required discriminators beyond common context |
| --- | --- |
| Record participation | Exact issuer-scoped Ref, source and extraction revisions, selector or field path, occurrence, contribution kind, applicable interval, payload and obligation binding |
| Directed edge | Exact from and to Refs, evidence Ref, assertion or extraction revision, predicate and role pin, role and argument ordinals, channel, direction and canonical pre-normalization weight |
| Seed or signal | Query revision, exact candidate Ref and channel, evidence and origin, metric, transformation and coefficient pins, position where semantic, raw contribution and approved seed policy |
| Selection control | Exact partition or index generation, membership or absence selector, stage, statistic or model revision, control inputs and ordering policy |
| Cohort input | Study revision, population and eligibility selector, observation Ref, feature and unit pins, time and availability window, assignment draw and weight, action and target study slot |

A generated score or rank cannot be known in advance. Admit the precise
input sites and pinned deterministic transformation into a reserved slot
first. Bind its realized result and full lineage for each subsequent use.
A seed score must never select its own authority. Neither a reader's query
nor a plugin may inject an unbound seed. Random tape allocation uses
admitted stable keys and stage. Never debit a shared random stream for
an excluded occurrence.

D1's Influence tuple (input, consumer, kind, site, group, occurrence)
indexes a private immutable manifest. A numeric site alone is insufficient.
Within each run require injective resolution of complete typed site keys
and exact correspondence between planned and actual uses. Preserve distinct
sites sharing an input. Reject duplicate, missing, surplus or ambiguous
bindings. D2's Link sort key omits the destination and weight. It cannot
serve as a grant key. Validate those fields even when all endpoints and
evidence occur in the same Snapshot. D3 MUST retain complete incoming
bindings, old and new subscriptions, route and policy dependencies and
every discarded competitor. Only logical supports have OR alternatives.

## GOL and explicit collaboration

Reuse GOL 0.3.0 through a trusted port. Partition binds two nonzero
commitments for tenant and immutable snapshot. Authenticate contents and
completeness independently. Identity preserves qualified issuer, pinned
kind and case-sensitive local key. D1 opaque UTF-8 keys may exceed its
ASCII domain. Require a verified injective mapping or refuse. SymbolRef
pins symbol key and module version. Also bind exact source, generation,
archive, deployed profile, imports and installation. Never substitute a
dense symbol index or plain name.

A use across owners, installations or plugins MUST have an approved directed route from the precise
producer output to the precise consumer input in the same tenant. Bind
both owners, installations, workspaces, ledgers, deployed versions,
artifacts, ports, symbols, mapping and route revisions, permitted fields,
action, purpose, destination, time scope, ceilings and effect obligations.
Require live producer export, consumer import and independent transform
decisions plus explicit selection approval for the operation. Matching plugin
names are insufficient across owners or installations. For multiple hops check every hop,
all original writers and an approved end-to-end path. No transitive,
reverse, wildcard or sibling-workspace delegation. A path through an
intermediate plugin cannot erase earlier restrictions. Cross-tenant
selection is outside this profile.

For direct lossless integer ports require Connection::accepts with exact
meaning, unit, time and representation, compatible bounds and control
flow. Test the actual value against both declared intervals. This static predicate does not validate
arbitrary record, graph or cohort exchange. Require a separately approved
and verified typed mapping for any other shape or refuse it. Use one
Computation per calculation with independently authenticated clearance.
Observe data, selector, model, cache, prior and control labels. Combine
Flow by join and check the actual sink, destination and purpose with
check_write before effect admission. Consume the entire operation on every
failure, including a failed check_write, which borrows its context. No reset, meet or receipt substitutes
for live authority. A missing restriction list supplies no positive grant.

## Execution and limits

1. Resolve the mandatory universe and current bindings before access.
   At the trusted boundary intersect read authority with exact influence
   authority before enrollment, candidate generation, blocking, statistics,
   ANN construction or traversal, seeded expansion, normalization,
   clustering, reranking, context packing and cohort formation. Only an
   explicitly restricted projection may omit excluded sites. A missing
   mandatory source, unknown decision or incomplete manifest aborts.
   Distinguish an optional denied raw proposal from a forged admitted use.
2. Compute componentwise minima of trusted host, operation profile,
   principal and applicable route ceilings for each admitted scope.
   Configure finite maxima for bytes, sites, distinct roots, per-writer
   and per-route occurrences, contributions per target and row, seed and
   edge mass before normalization, fan-out, hops, comparisons, iterations,
   selected rows, draws, model calls, transfers and elapsed work. Use
   checked arithmetic and declared units. Missing required ceilings deny.
   Reserve before allocation and debit every admitted use, including
   aliases, rejected competitors and residual tests. Enforce cumulative
   operation bounds across workers, pages, retries and child operations.
   Replays cannot replenish allowances or repeat effects. Preserve lower
   kernel limits. Isolate raw authorization work and queues so denied
   material cannot consume visible budgets. On excess reject the operation
   uniformly. Never truncate a mandatory cohort to fit.
3. Amarth MUST receive a closed study manifest. Bind eligibility and
   exclusion, comparator, missingness, treatment, outcome, adjustment,
   sampling, censoring, weights and preprocessing as separate sites.
   Require explicit permission for each role even when one observation
   fills several. Preserve joint identity draws and shared roots. A recall
   winner or prompt is ineligible as study evidence absent a separately
   approved sampling design and selection assumptions. Require study
   review and fresh identification after a membership or mapping change.
4. Any changed grant, route, writer attribution, seed policy, input or
   selector invalidates dependent uses. On rights loss cancel, discard
   pending results and prohibit consulting old state before readmission.
   Rebuild under a new scope. Revalidate complete controls and losers at
   every handoff, stream chunk, effect, replay and release under a common
   fence ordered with every relevant revocation. A gate that cannot
   serialize acceptance must refuse. Reconcile uncertain effects by
   scoped journal. Invalidation alone cannot schedule a transfer.

## Acceptance vectors

* Admit a same-tenant laboratory measurement through an approved direct
  integer route for one consumer's study feature. Verify exact delivery.
  Independently substitute writer, deployment, port, unit, purpose,
  destination, ledger, action, study slot or revision. Reject each,
  including use as an outcome, reverse export or unapproved third hop.
* Retain a readable record while denying its ranking influence. Pair raw
  histories differing by its links, seed proposals, duplicate text, term
  frequencies and summary input. Require identical authorized arrays,
  ranks, statuses, cursor bytes, cohort membership, draws and effects.
  Repeat with a foreign tenant and warm, evicted and restored indexes.
* Change only Link.to or weight under an unchanged sort key. Swap roles,
  repeat an ordinal, substitute a selector, remove a contributing writer
  or replay an approval into a different run. Require rejection before use.
* Admit an edge without seed permission and a seed without edge permission.
  Test each direction separately. Revoke a nonwinning contributor during
  ranking and a cohort exclusion during inference. Neither stale result
  may cross the fence. A prior completed disclosure stays journaled.
* Exercise exact ceilings and one over each, aggregate overflow across
  routes and workers, a retried page and a lost acknowledgement. Require
  no duplicated effects, silent sample thinning or visible quota consumption
  from excluded inputs. Verify missing capabilities fail closed.

These are proposed tests. No production authorization, formal proof or
empirical resistance follows from the specification.
