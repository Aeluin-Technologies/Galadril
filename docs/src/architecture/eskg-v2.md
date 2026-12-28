# ESKG v2 in the plugin instance lifecycle

The first consumer is a complete, single-entity GOL observation partition.
Install the [database migration](../../../database/README.md) before enabling
knowledge queries. Keep the existing immutable GOL ledger, signed evidence
pages and source publication history. The [v1 graph](eskg.md) still owns
search, traversal and existing analytical projections. Installation creates
no deductions from those tables and does not migrate historical assertions.

## From an observation to a conclusion

1. Registry approves a plugin release and its business context. The installation
   must have an active GOL source generation. Approval alone grants no read,
   transfer or write access.
2. The producer submits a complete, explicitly reviewed replacement using
   the existing instance command. On a lost acknowledgement reuse the same
   request ID and identical input. Vision hosts can correlate a durable
   inference to its reviewed command with [Capture](../../../platform/vision/README.md#approved-observations-and-certified-knowledge).
   A producer must independently retain the source, publication, model,
   clock and uncertainty evidence under the source policy.
3. Studio and the SDK send the expected revision as a decimal string with
   the existing knowledge selector. An older client can still select the
   current head by omitting the pin. A supplied pin must match exactly.
   Gateway reads committed observations and the named rules from the
   authorized source. It rejects linked records, roles, attachments and
   external assertions for this profile.
4. Gateway checks GOL's independent certificate against the ESKG model and
   its supports. Private evidence binds the revision, writer, original
   command, occurrence order and polarity. Gateway records the input,
   publishes the checked result and reverse dependencies, and rechecks the
   head and current authority before disclosing it. The database role
   cannot advance the authority epoch. A pending record needs an identical
   retry under fresh authority. The outbox records intent only.
5. The existing browser response contains a status, revision, GOL certificate
   and opaque locator. Recovery checks both private custody and the journal.
   A correction using the predecessor locator advances exactly one revision.
   A fresh evaluation starts a separate component at the selected head.
   It cannot repair a missing predecessor. Pre-v2 locators lack a checkpoint.
   Request a fresh evaluation explicitly after upgrade. Keep old evidence for
   audit and never reinterpret a failed replay as an empty result.

A domain binds the installation, workspace, user, definition, query, authority,
audience and first revision. Browser and model reads have separate chains.
The observation profile accepts at most 64 KiB of input and 4,096 tuples.
The shorter limits of the proof store, maintenance manifest, reverse postings
and 16-revision custody interval also apply. Capacity errors withhold the
answer. A fresh query can establish a new baseline without relabeling old
positions.

## Controlled model transfer

An approved root can declare up to 16 ground propositions in
`business_context.model_questions`. Each declaration contains `root`, `name`,
`program`, `predicate` and ordered `arguments`. The name cannot collide with
a selectable scalar on the same root. The [Paths example](../../../tests/e2e/fixtures/paths/galadril_plugins/paths/plugin.json)
illustrates this declaration.

Studio displays the exact proposition. The user chooses one name, a model
and a question. Any change resets consent. The temporary Pengolo generation
pins the selected name, root revision, definition digest and resulting status.
Gateway requires transfer permission to the external model for the entire
input and checks the named program's flow. Scribe receives the answer
through a generation-bound host operation. The provider projection contains
only the revision and the selected name with its four-valued status.
The host supplies no ranker, raw observations or proof in this mode.
Re-reading a generation reauthorizes the answer. Revocation cannot retract
bytes already received by an external provider.

## Release boundaries

The shared database head lock and journal fence protect the private write.
SpiceDB, Registry activation and external delivery still use fresh point
decisions. They do not participate in one distributed commit. Fencing a
domain stops its replay. Reconciliation after rotation requires the owner.
Keep deployments requiring serialized external release disabled. Retain
the private ledger during rollback. Stop new publication and drain readers
before switching back to a compatible service revision.

This profile does not implement arbitrary historical queries, automatic
identity changes, causal identification or cross-package evidence sharing.
The [consumer contracts](eskg-research/consumers.md) describe their additional
requirements. The [qualification scenarios](../../../tests/e2e/fixtures/paths/README.md)
separate the browser and model lifecycle from native pipeline execution.
