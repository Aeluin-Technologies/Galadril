# ESKG canonical GOL adapter

This isolated crate validates complete, active GOL instances for private
reasoning. The [canonical package](canonical.gol) implements a bounded profile
of the [twelve object proposal](../../../docs/src/architecture/eskg-research/ontology.md).
It imports the standard Attitude enumeration. It installs no definitions, opens
no routes and makes no service calls.

## Model binding

Compile the bundled sources with `Model::compile` and an independently chosen
GOL SecurityEnvironment. The archive covers the canonical package and the
four GOL standard modules. The adapter opens that archive by its GOLC header
pin. A host must compare the pin with an independently authenticated approved
publication and bind its source, deployment, profile and permissions. A locally
computed digest alone cannot establish trust.

GOL restricts local invariant contracts to effect-free projects. For the
canonical declarations the adapter additionally analyzes the same source and
its exact import closure without the effectful, unimported gol.operations.
It compares each symbol projection with the five-module project and uses
GOL's own local invariant contracts and instance validator. These projections
remain private. Extending the package with effects or protected declarations
requires a new review of that boundary and authorized full metadata access.

## Host contract

- Supply an authenticated `Manifest` for one decision and a matching core
  `Ref` and GOL `Instance`. The definition ID is the local declaration name
  and its revision identifies the immutable host manifest. The issuer binds
  workspace, installation, owner and collection. This profile uses canonical
  GOL instance UUIDs as object keys and positive decimal row revisions.
- Implement `Host::check` before validation and again over the complete ordered
  resolution. Verify the model dictionary, exact cut, caller, all metadata and
  value rights, referenced documents, controls, host handles, and completeness
  under current policy. Opaque handles include immutable payload, procedure,
  statement, source, support, candidate and change manifests. Require a unique
  proposition per statement ID in the pinned model. No string conveys rights.
- Implement `Host::resolve` against the same snapshot. The adapter checks each
  endpoint's expected GOL symbol, active publication identity and scoped core
  address. All editions and control obligations remain with the host. A
  refusal, unavailable endpoint or stale manifest fails the whole operation.
- Retain the checked row and its named occurrences. The acquisition profile
  uses a buyer, one to 32 sellers, a target and an event. Price and currency
  belong to the whole relation. Use another reviewed predicate for different
  roles. The host checks real-world constraints such as participation,
  currency scale, source custody, and whether event and relation refer to
  the same occurrence.
- For an independently authenticated, validated and GOL-decoded
  `gol.operations.EvidenceRevision`, `Checked::check_contribution` checks the
  proposition namespace, ID, validity and attitude. A hypothesis stays a
  candidate. An observation alone never authorizes positive support. Keep the
  original observation time separate from production, recording and first
  availability. Sequence, withdrawal and assessment remain the responsibility
  of the standard GOL history over a complete admitted partition.

The [maintenance library](MAINTENANCE.md) uses GOL for bounded inference,
revision and proof verification. The [private writer](../postgres/README.md)
handles transactional publication. See the [future consumer contracts](../../../docs/src/architecture/eskg-research/consumers.md)
for the remaining owner obligations. Production authorization, instance
migration and external delivery remain separate. The host must enforce predecessor rules, key
uniqueness, exact references and current rights atomically at each effect.
No core tuple validator is fabricated from local checks.

Run `//platform/eskg/gol:gol_test` in the repository's remote profile. Tests
use only synthetic authority revisions, a closed profile and fixture host
responses. They cannot establish production authorization.

## Split-register development profile

The test-only [register peer](register_profile.rs) compiles a finite GOL rule
that joins intake and receipt fields by nominal role. It checks each derived
closure with GOL's verifier before returning either row. The profile includes
two fixed receipt layouts with the birth and issuance fields exchanged.
Each output row gives the layout number followed by zero-based receipt
positions for cohort, region and birth, in that order. Ambiguous or missing
matches fail the entire projection.

The binary reads no observations, hidden identities, outcomes or labels.
It models a static administrative mandate using a synthetic scope. It grants
no access and verifies no live deployment. In the factorial experiment,
compare against the same mapping exported directly and against a positional
control. A gain over positional matching alone measures the value of knowing
the roles. It cannot establish an advantage over a matched lookup.
Run `//platform/eskg/gol:register_profile_test` on BuildBuddy for all 24
permutations, malformed roles and the exact two-row protocol.
