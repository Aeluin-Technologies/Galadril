# Law

Law 0.4.0 supplies the jurisdiction-neutral case workspace and the
[shared legal ontologies](ontologies/). An installation can open a matter
before any forum, procedure or applicable law has been identified. No
jurisdiction, forum, tradition or procedural role is assigned by default.

## Installation

1. Build the independent `//plugins:law_proposal_linux` worker on BuildBuddy.
   Verify the OCI manifest digest. Pass the reviewed `sha256:` digest to
   `//plugins:law_approval` through `--image-digest`. To merge with an existing
   catalog, also provide `--existing-catalog` and the catalog on standard input.
   The command writes a candidate catalog to standard output. Review it
   before installation. Changing a pinned image requires a new release.
2. Approve and activate `law.algorithm.open_case` for the intended tenant.
   Publish `law.socle` 0.7.0 with its platform time dependency. Bind the
   workflow to that publication and provision the required resource access.
   Access to the Studio pages does not grant instance or Library access.
3. The application works on its own. Publish optional ontology packages
   only with their exact dependencies. In particular, `law.correspondence`
   requires Utils 1.1.0. Publishing a compatible type grants no transfer
   permission. Separate procedural applications require their own installation,
   approvals and workspace. They share definitions without implicitly sharing
   records.

## Open a case

In Studio, select **Cases** in the authorized workspace. Enter a pseudonymous
title and, optionally, an internal reference. Review the values before
creating the record. Keep private identities out of these labels.

For an isolated workflow, supply only the following projection under `data`.

```json
{"title": "Project P-17", "reference": "2026/014"}
```

The [worker](pipelines/cases.py) takes no parameters and loads no model.
It trims surrounding whitespace and rejects blank or multiline labels.
The title can contain up to 256 characters and the reference up to 128.
The result at `algorithm_results.case_proposal` contains only the local
symbol `Case` and its proposed fields. It has no write effect.

A trusted host presents those fields for independent human review, obtains
the current definition through `describe("Case")` and prepares a separate
`InstanceCommit` with expected revision zero. The host chooses the instance
and request UUIDs. Submit the Vision result via `commit_proposal` with
`output_key="case_proposal"` and the approved command. An uncertain outcome
requires reconciliation with the same identifiers and identical input.
Neither a reference nor a repeated title is a deduplication key.

## Extend the record

- Add each proceeding separately through `CaseProceedings`. Associate the
  forum, contested acts, decisions, appeals and related proceedings through
  their own links. Use `Appearance` to qualify a participant in a particular
  proceeding, including any representative.
- Record each applicable legal system in `LegalOrder`. Use `GoverningLaw`
  to scope it to a matter, proceeding or issue. A legal system may have
  multiple traditions. Record how an authority is treated and the weight
  attributed to it in that system through `AuthorityTreatment`.
- Associate exhibits with authorized Library documents. Distinguish excerpts
  from assessments of fact and retain contradictory readings. Record rule
  versions, triggering events and assumptions when reviewing dates.

The existing ontology revisions remain immutable. Review obsolete enum
values, representation links and source references before migrating a
record. An older procedural role cannot establish the same role in every
proceeding. Recheck all endpoint permissions before submitting replacements.

`//plugins/tests:law_foundation_test` exercises the independent manifest,
generated release and no-model proposal. Live publication, human review and
persistence must also be verified in the target deployment.
