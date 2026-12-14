# Legal ontology

Law 0.4.0 supplies shared vocabulary to independently installed applications.
Its module identifiers remain stable for existing GOL references. Deploy
the modules in dependency order.

| Module | Version | Scope |
| --- | --- | --- |
| [law.socle](socle.gol) | 0.7.0 | Legal orders, matters, proceedings, parties, decisions, legal sources and operational records |
| [law.ecritures](ecritures.gol) | 0.6.0 | Filings, revisions, claims and authors |
| [law.moyens](moyens.gol) | 0.5.0 | Arguments and their supporting authorities |
| [law.preuves](preuves.gol) | 0.5.0 | Allegations, assessments, documentary exhibits and judicial findings |
| [law.contentieux](contentieux.gol) | 0.5.0 | Procedural events, notices and provisional deadlines |
| [law.correspondence](correspondence.gol) | 1.1.0 | Optional integration with Utils 1.1.0 |

## Jurisdiction and authority

A legal order can draw on several traditions. A matter can have different
governing orders for different proceedings and issues. Record a separate
`GoverningLaw` for each allocation. The court hearing a dispute does not
by itself determine the applicable law.

A research note identifies a versioned source and its dates. Associate
an `AuthorityCitation` with that note and the relevant order through
`AuthorityTreatment`. Record the proposition, exact passage, treatment,
weight, reasoning and assessment date. Cite a provision or a decision when
appropriate. The applying decision is distinct from the decision it cites.
For example, one court might distinguish a prior holding that another
court followed. Preserve both assessments. The source has no global weight.

The Registry compiler test builds an independent common-law module that
imports only the shared foundations. Its holding references the decision,
citation and legal order and separates the ratio from optional dicta.
A civil-law consumer can instead cite a versioned provision in its analysis.
Neither consumer needs a particular national procedure or the mail plugin.

## Party identity and participation

Version 0.7.0 adds the optional restricted field `Party.party_kind`. Use
`natural_person` for an individual and `legal_person` for an organization
with legal personality. Use `other` for another known category. Leave
unclassified parties unset when migrating a 0.6.0 graph. Never derive the
kind from a name, an address or the presence of a representative. Republish
the dependent imports and migrate linked records together under fresh pins.

Representation belongs to each appearance. An explicit `self_represented`
participation has no representative. A missing mode makes no assertion.
Keep private residential addresses in the signer's vault.

## Versions and migration

The 0.6.0 vocabulary uses neutral codes for procedural stage, representation,
decision type and filing kind. Preserve the original definition pins and
review each translation before submitting a linked replacement. Recheck
the active generations of dependent packages even when their own local
vocabulary is unchanged. Source revision and generation remain part of
every definition pin.

Record representation on a participation linked through `Appearance` to a
party and a proceeding. The historical `PartyRepresentative` relation alone
cannot establish that a mandate applies in any specific proceeding.
A dependent application must review the original scope. No activation
automatically converts a mandate or reclassifies a filing.
