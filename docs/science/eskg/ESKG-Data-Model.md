# ESKG v2 data model

Draft 2.0, revision 1. This logical contract specializes the common scientific
records and the [memory design](../../src/architecture/eskg-memory.md).
Names describe validated values and relations. They do not declare a second
GOL schema or a published serialization.

## Identity and record keys

Every key, unique constraint and reference below includes the verified tenant.
The issuer injectively binds owner system, installation, workspace and
collection. At import, an
injective map from (owner system, installation, workspace, collection, local
key, structural kind) to a tenant object preserves the original reference.
Equal local strings in different contexts do not establish correspondence.
Never recycle a key, including after erasure, split, merge or rollback.

| Logical record | Key and payload | Invariant |
| --- | --- | --- |
| Object | Stable = (tenant, issuer, kind, opaque key), origin, owner | Immutable kind. A line is an object with its own succession order. |
| Revision | Ref = (Stable, opaque revision), predecessor, private commit, operation, payload, obligations | One canonical value per Ref. Unique successor per predecessor including genesis. At most one edit per line per commit. |
| Lineage | (child Ref, operation, parent Ref), transformation pin | Every parent precedes its child. A many-parent merge creates a fresh line. |
| Incidence | (assertion Ref, declaring relation, role key, ordinal), address | One validated tuple per revision, indexed in both directions. |
| Source use | (consumer Ref, field path, use ordinal), source Ref, selector, transform path, root set | Preserve duplicate mentions and source families. |
| Run | Run Ref, scope, profile, input manifest, dependency generations, tape, limits, diagnostics, receipts | A retry cannot move a cut or change a program. |
| Influence | (input Ref, consumer Ref, kind, site, group, occurrence) | Retain data and controls, including losers and prior state. |
| Selector | Selector Ref, admitted partition, predicate pin, role and key range, time filter, membership frontier | Version even an empty answer. Subscribe to additions and removals. |
| Change | (commit, ordinal), scoped request key, before and after Refs, complete batch size, outbox | Publish and apply all rows of a batch together. |

Use tenant-leading indexes on (line, descending commit), (target, role,
assertion), (consumer, group, site), (input, kind, consumer) and partitioned
selector ranges. Keep transaction ends as a derived index over successors.
A tombstone is a new revision. Closing an interval must leave its predecessor
bytes intact. Immutable objects referenced from a different owner require an
authenticated availability and dependency manifest at the cut.

An entity identifies a referent in its owner's catalog. An event identifies
an occurrence. A state asserts a property over a time extent. An observation
identifies an act of acquisition independently of the event reported or the
subject eventually selected. A latent identity is a versioned hypothesis
over occurrences. A decision carries actor, policy, selected hypothesis,
alternatives and reversal lineage. Neither a merge nor its reversal rewrites
a source occurrence. Multiple textually identical reports keep separate lines.

## Assertion and role binding

An assertion revision contains a predicate definition, explicit positive or
negative polarity, ordered role occurrences, typed values, time, epistemic
kind, attribution, assumption environment, competing references and source
or support bindings. Bind business definitions through the complete
[GraphGolReference](../../src/architecture/eskg.md) tuple (tenant_id,
ontology_id, ontology_version, source_revision, generation_id, symbol_key,
symbol_kind), issuer and namespace, compiled digest, import closure,
verification evidence, approved installation, deployment, profile and
required capabilities. Check a separately trusted minimum profile.
Resolve the exact deployed contract through the GOL owner. Missing roles,
capabilities, approval or dependencies fail admission. Unclassified
structural records cannot be used as typed premises.

1. For each declared role, read its key, direction, target type, min/max
   multiplicity, order and alias rules from the verified contract. Bind
   actual values, units and refinements through GOL. Reject unknown roles,
   noncontiguous zero-based ordinals, overflow, missing requirements, extra
   targets and forbidden aliases across roles. Check the whole tuple before
   emitting any incidence. Do not infer defaults from column order.
2. A role value is a GOL-authorized typed literal or an address. Literal
   values do not implicitly create walk vertices. An address is either
   Exact(Ref) or AtCut(Stable), as declared. The first
   cites that immutable revision subject to present rights and retention.
   The second resolves the live head at the recording cut. Record both the
   selector and resolved Ref in the run. A missing required endpoint
   invalidates the tuple. An exact historical citation alone cannot satisfy
   a premise requiring a currently valid target.
3. Preserve role and argument ordinals and original terms through any
   GOL equality rewrite. For proposition comparison, use
   declared role order and, inside unordered roles, sort canonical typed
   target values as a multiset, preserving multiplicity. For ordered roles
   retain ordinal order. Equality uses the declared addressing semantics.
   Keep the resolution manifest even when a stable key compares equal.
4. A binary relation is one assertion with two declared positions. An
   n-ary transfer might bind sender A, recipient B, specimen X and two
   readings of observer C at ordinals 0 and 1 if repetition is allowed.
   Removing just ordinal 1 requires a complete successor. A path from B
   through the transfer to C establishes no additional business predicate.

A round-trip fixture uses three roles with binary targets. The tuple sets
{000,011,101,110} and {001,010,100,111} have identical pair projections
with counts. Grouping by assertion Ref must recover the corresponding four
tuples without fabricating the other four. Preserve direction on v1 edges.

## Evidence, time and correction

A measurement references observation, feature, property, procedure, sensor,
calibration, sampling support, raw quantity, unit, uncertainty model and
detection limits. Separate observed, censored (bound and direction) and
missing (reason) values. A normalized value cites its conversion revision.
A calibration edit invalidates conversions while retaining the raw signal.
A sample does not imply persistence without a rule and expiry.

Bind every field to the evidence revision, captured time, extraction pin,
coordinate frame and selector. Check UTF-8 byte boundaries for text,
table and header identities for cells, page dimensions and rotation for
polygons, sample rate and channel for audio, track and rational presentation
timestamps for video. Validate bounds against that asset. Retain the ordered
crop, resampling, OCR and clock transforms and their uncertainty. Reject
incompatible frames or lost mappings when exact citation is required.
Keep payloads with the owner. Two captions of one frame share a root.

Use signed integer UTC Unix microseconds with POSIX leap semantics for the
common clock. Preserve original basis, offset, precision, uncertainty and
conversion pin. Require explicit zones and checked conversions. Reject
loss unless the approved mapping records the rounding. Independent clocks
require an admitted alignment. Extent variants are Point(t), Period(a,b)
with a < b, From(a) and Unknown. From has no finite upper bound. Unknown
participates only in explicitly undated retrieval.

For a closed recording cut r, select each line's latest commit ≤ r, then
drop tombstones, then match phenomenon time. The recording interval begins
at the commit and excludes the next commit on that line. Determine current
eligibility for the entire selected version, never fall back to an older
permitted row. Keep raw counters private. A missing history prefix cannot
yield an empty result by default.

| Query | Point(t) | Period(a,b) | From(a) |
| --- | --- | --- | --- |
| At(v) | t = v | a ≤ v < b | a ≤ v |
| Overlap(s,e), s < e | s ≤ t < e | a < e and s < b | a < e |
| Amarth closed sample window, s ≤ e | s ≤ t ≤ e | require sampling contract | require sampling contract |

Deduplicate points shared by adjacent closed windows by occurrence Ref
when pooling. Never add a tick at the maximum instant. Production,
phenomenon, availability and record times are separate. A forecast also
requires availability and a recording cut no later than its origin.

For uncertain times quantify over a nonempty joint set of admissible
realizations. Certain requires every realization, possible requires one.
Two individually possible facts may never coincide. Reject unsupported
uncertainty models. Evaluate simultaneous premises on constant-membership
slices and separately at point boundaries. Coalesce only identical values
with identical provenance. Time-generating recursion requires a separate
bounded profile and verifier.

At commit 1 record [0,10), then replace with [5,15) at commit 2. At 3 the
answers are present then absent. At 10 they are absent then present.
For a partial edit of [2,4) in the original instead, retire the line and
atomically create [0,2), the replacement and [4,10) with ancestry to the
original. Validate disjointness and exact coverage including declared gaps
under predecessor comparison. Allow independent reports to overlap.

## Epistemic and scientific results

Group reports by predicate pin, canonical arguments and values, applicable
slice and compatible environment. Keep polarity separate when comparing
opposites. A quotation supports an attribution. Only an authorized rule
can use it to establish the quoted proposition. Distinguish observation,
reported statement, hypothesis, deduction and decision. Retraction removes
support. Only explicit opposing evidence contributes the opposite sign.

Only logical supports have AND/OR semantics. Every rank competitor and
population choice remains a dependency. A justification group binds one rule pin, grounded substitution, ordered
AND premises, conditions and supporting or opposing conclusion. Alternative
groups are OR witnesses. Preserve every enabled group and the first rooted
witness order required by GOL. Keep recursive support edges inside a
certified result distinct from its well-founded production ancestry.
Reference the independent verifier, input completeness evidence, receipt
and retained dependencies. In one complete environment, the two sign bits
give neither, positive only, negative only or both. Disagreement across
exclusive worlds stays separate. Missing access, budget exhaustion and
incomplete evidence produce no logical result.

| Variant | Additional mandatory content |
| --- | --- |
| Identity or relation posterior | Random variable, joint support or approximation, conditioning model, constraints, evidence families, normalization and convergence diagnostics |
| Retrieval signal | Channel, metric and scale, profile, rank, admitted contributors, approximation and occurrence witnesses |
| Causal candidate | Variables and units, graph family, marks at both endpoints, lags, possible latent causes, selection and regime assumptions |
| Identified functional or bound | Target intervention and contrast, population, assumptions, identification argument or partial identification limits |
| Estimate or simulated outcome | Functional or mechanism revision, estimator or simulator, input window, uncertainty and diagnostics |
| Proposed experiment | Design, constraints, target and unresolved obligations, with no execution authority |
| Abstention | Approved reason category and eligible scope, distinct from failed admission |

Round-trip a circle endpoint without orienting it. Never convert uncertain
adjacency to v1 CAUSES. Keep BM25, embedding metric, walk mass, fused rank
and reranker output in separate variants. A conversion to a different
scientific meaning requires a new admitted operation with its own premises.
