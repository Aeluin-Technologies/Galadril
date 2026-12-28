# Consumer contracts for ESKG

The [v2 integration](../eskg-v2.md) describes the implemented observation
profile and the limits of its authority and recovery guarantees.

This document defines candidate handoffs for review after qualification.
It establishes no network endpoint, deployed ontology, claim of calibration
or right to install or publish. Consumers remain independent owners of
their contributions. The [canonical package](../../../../platform/eskg/gol/canonical.gol)
is the executable example for version 1.0.0. The source of a declaration
and its admitted publication must both be pinned.

## Write contract

The producer submits a GOL instance and its immutable support material to
its existing authenticated owner. The owner resolves the following records
in one authority scope. A client cannot supply an authoritative clock,
tenant, grant, label or published predecessor by placing it in a payload.

| Record | Required binding |
| --- | --- |
| [Manifest](../../../../platform/eskg/gol/src/admission.rs) | Approved model symbol, exact definition and GOL publication pin, owner workspace, installation and live binding context. |
| [Ref](../../../../platform/eskg/core/src/domain/identity.rs) | Tenant, issuer, kind, stable object key and immutable revision. The issuer binds owner, collection, installation and workspace without aliasing. |
| Statement | Model and positive statement ID, canonical typed proposition, validity and explicit GOL attitude. Preserve independent positive and opposing contributions. A replacement has a predecessor. A change of proposition requires a linked withdrawal and issuance. |
| Provenance | Exact activity and agent, source manifests, model or rule revisions, ordered proof inputs, controls and selection coverage, including alternatives and negative reads. Bind the labels and permissions of every influence. |
| [Command](../../../../platform/eskg/postgres/src/binding.rs) | Verified scope, request and business identities, expected committed head, fence epoch, authority and definition commitments, complete input commitment and canonical bytes. The delivery intent is separately bound to the computed result. |

Validate references through the GOL host before and after resolution.
Resolve external handles under the same authorization and retain the exact
bytes for replay. A string field in the canonical package identifies a
host-validated immutable manifest. A producer cannot smuggle an unchecked
record or a new type declaration through it. Formalize new producer-specific
profiles in GOL and review them before admission.

Use signed UTC microseconds. An event interval is half open. The observation
clock can predate or follow the start of validity. Keep production, recording
and first publication distinct. The core can represent an explicitly
unavailable observation time. The current GOL observation profile requires an
aligned clock, so withhold unaligned captures from that profile. A retrospective
correction adds a new recorded revision. It leaves prior published cuts intact.

## Producer profiles

### LI-ESKG

Supply one `Hypothesis` per proposed identity statement. Bind `protocol` to
the versioned model, candidate generation method, calibration population and
abstention rule. Bind `candidates` to the complete distribution. Require
canonical ordered candidate references, the unresolved outcome, support
and opposing evidence for each, and a declared numeric interpretation.
For a categorical probability distribution require distinct mutually
exclusive outcomes, nonnegative finite masses and exact normalization
under the declared decimal convention. Preserve uncalibrated scores as
scores. Missing calibration requires abstention from automated selection.
Do not renormalize an authorized subset or reveal excluded candidates.

A proposed merge or split cites every predecessor and proposed successor.
Preserve existing object keys, assertions and roles. A separate authorized
decision is required for a transition. A candidate distribution, maximum
score or change of model cannot perform it. Retraction invalidates each
dependent selection, including decisions for which the candidate lost.

### Amarth

A causal hypothesis uses the same candidate boundary. A reported conclusion
uses `DerivedKnowledge` with `conclusion`, `derivation`, `premises`,
`ruleRevision` and `supportManifest`. The latter binds the estimand,
population and time window, identification assumptions, observations and
exclusions, alternative models, uncertainty, procedure and versioned
artifacts, seeds and proof obligations. Keep inferential status and model
scope separate from observed facts. A different assumption or model requires
a new revision and fresh eligibility checks. GOL verification of a logical
implication cannot establish causal identification.

### Vision and Ringil

A capture binds `Observation.origin`, `capture`, `subject` and the payload
manifest. Preserve the acquisition source, sensor or model revision, clock
alignment, uncertainty and evidence quality. A separately issued assertion
can cite the observation. Ringil may report a time-bounded `Event` with
its participants. Use reviewed GOL roles for qualified relations. Keep raw
bytes behind their own access policy. No data read, inference or ESKG
response authorizes an actuator or flight command.

### Plugins

Use the approved installed ontology revision and the Registry publication
lifecycle. Bind every object to its originating installation. Reauthorize
cross-package references at the target owner. Map a predicate to its actual
GOL declaration. The acquisition example's buyer, seller, target and event
roles are specific to that predicate. Validate the full effect graph through
GOL before permitting pipeline side effects. Logical recursion cannot
license an effect cycle.

## Studio and Pengolo reads

Bind the caller, workload, purpose, audience, destination, operation,
tenant, visibility domain, selection manifest, active policy and historical
position before evaluating. For a history line supply its stable address,
the valid instant or overlap interval and a published knowledge position.
Resolve the head first, then test validity. Ask about the same valid instant
at two positions to compare before and after a correction. For tied
publication times use the original committed position.

The [history boundary](../../../../platform/eskg/core/src/application/release.rs)
allows only the selected authorized record or an authorized absence. A gap
in coverage or access is an opaque refusal. A fact view can expose the
GOL status unknown, supported, refuted or conflicting only within a complete
admitted view. A private [explanation](../../../../platform/eskg/gol/src/maintenance/lineage.rs)
binds the expected cut and dictionary, all groundings, base issuers and
proof occurrences. A separate audit authorization must cover that complete
slice and the controls for the cut. Never export private dependency counts,
discarded candidates, internal identifiers or denial causes.

Revalidate historical and present obligations under a guard held through
handoff. Cancel on any changed dependency or revoked authority. Invalidate
derived views, cursors and workload measurements when their bindings expire.
Existing Gateway checks are point decisions. Their pagination and ranking
are outside this serialized release contract. Withhold production use until
an owner can provide complete authorized input selection, revocation
serialization, independent custody and recovery after authority rotation.

## Retry and adoption

An exact retry can recover a pending or active internal result under fresh
authority. Changed payload, predecessor, grant or audience requires rejection
of the replay. On a lost acknowledgement resolve the original business
identity before attempting another external effect. No implicit promotion
or retry under a broader privilege is allowed.

Each future adapter must pass the [controlled histories](../../../../platform/eskg/scenarios/README.md)
with its own authenticated captures. Add issuer failure, rotation during
delivery, duplicate and reordered input, unavailable proof, clock skew and
cross-installation denial. Exercise actual owner persistence and delivery
separately. Until then, the fixtures remain simulations.
