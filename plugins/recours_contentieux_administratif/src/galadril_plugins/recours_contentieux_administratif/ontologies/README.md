# Litigation workspace

The administrative plugin publishes the Studio contribution under
`recours_contentieux_administratif.algorithm.propose_evidence`. Review the packaged
[marketplace entry](../marketplace.json) separately from the executable
digest and [manifest](../plugin.json). Publish `law.socle` 0.6.0 before
its dependants. The main workspace needs only this package. The optional
`law.correspondence` package pins Utils 1.1.0 and requires separate
publication of the imported modules.

## Administrative specialization

[administratif.gol](administratif.gol) 0.6.0 imports Law. An
`AdministrativeApplication` links the principal proceeding to the remedy
sought and an optional challenged act. A `PriorReview` records submission,
receipt, authority, optional rule and response independently of the judicial
application. Record an `InterimRelief` request against its own proceeding
and normative version. Link the principal application when one exists.
These declarations classify records. They establish neither admissibility
nor the satisfaction of conditions for relief.

Studio operates on the shared Law workspace. The specialist package is
available to separately authorized GOL consumers. A shared `ContestedAct`
describes an act challenged in a proceeding. The administrative source
model adds the issuing authority and underlying documents.

## Recording a case

The host resolves local symbols against one approved module. The Studio
workspace uses the operational records in Law’s `law.socle`. The
specialist modules describe richer extraction outputs. In particular,
`law.ecritures::Filing` and `law.preuves::Exhibit` have independent
definition pins. Never substitute them for same-named workspace symbols.

1. Choose an authorized workspace for the case. Create a `Case` with its
   internal reference, then one `Proceeding` per court proceeding. Record
   each link with `CaseProceedings`. Use `ProceedingAppeals` or
   `ProceedingRelated` between proceedings. Do not copy a court number onto
   the case as its identity.
2. Use a pseudonym for `Party.name`. Record a `Participation` for each
   procedural capacity. Bind it through `Appearance` to the participant,
   proceeding and optional representative. Verify any change in mandate.
3. Attach Library IDs to each numbered `Exhibit` through the instance
   body's documents. Link it to the case, proceeding and filing through
   `CaseExhibits`. Reuse the authorized document ID across productions.
   Record the source fingerprint and passage for traceability. Document
   import declarations permit consideration of a source type only. Check
   source read and transfer, destination write and document access separately.
4. Review the exact page and digest for an `EvidenceCandidate`. The
   proposal binds its passage to the source document. The fingerprint
   identifies an interpretation including its location and stance. Keep
   contradictory interpretations separately. Use `CaseEvidence` and
   `CaseFacts` to connect them to exhibits and assessments. Recording a
   judicial finding requires human review of the decision.
5. Link relief, grounds and arguments through `CasePositions`. Record
   procedural events and receipt dates with `CaseTimeline`. Treat every
   `DeadlineReview` as provisional. Retain the triggering event, assumptions,
   rule and its version. A date string alone cannot establish timeliness.
6. Keep the official source identifier, version, applicability and
   verification dates on each `ResearchNote`. Link a note to its case
   and optional position. Keep the body of the filing pseudonymized.
   Confidential details use the approved private slots with a 365-day
   lifetime. Confirm the deployment's retention policy before enrollment.

A relation enforces endpoint types and cardinalities. Human review must
also check that the selected proceeding belongs to the intended case.
Context projections are bounded direct neighborhoods. A case view may
need additional authorized queries for each proceeding. An approval,
a UI route and an existing link each convey no access on their own.

## Moving from 0.5.0

Retain the immutable source revisions and pins. Inventory each affected
participant and all incoming links under its original authority before
updating. For every old party, verify the pseudonym and any public address.
Review the original representation and representative links independently
for each proceeding. Create the corresponding participation and appearance
only when the scope of the mandate is known. The old global representative
link is excluded from Studio. No release script infers a mandate or deletes
those records. Submit reviewed full replacements with the previous pin and
expected revision. Reconcile linked IDs, source assertions and denials
before retiring any older data. Stop on unresolved links or missing grants.


The offline helper `migrations.legacy_codes.translate_codes` proposes a new
body for a reviewed 0.5.0 proceeding, judicial decision or specialist
filing. It preserves source assertions and links. Review the original text
and the proposed code before preparing an SDK migration. In particular,
`arret` maps to `ruling` without implying an appellate court. The free-text
kind on the workspace filing is unchanged. The helper rejects party-level
mandates. No helper sends a command or grants authority.
