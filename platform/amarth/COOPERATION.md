# Selective scientific review

## Protocol before evaluation

This extension only proposes private follow-ups. The autonomous result is
always retained. Keep all alternatives, valid conditions, contradictory
findings and abstentions. Compare performance on matching questions, samples,
vintages and horizons. A common structural prior can couple two estimates
even with different observations, as illustrated by
[Del Negro and Schorfheide (2004)](https://doi.org/10.1111/j.1468-2354.2004.00139.x).
Separate common information from disjoint declared sources. Even disjoint
digests cannot establish statistical independence. No forecast improvement,
identification or benefit of cooperation is presumed. Prior negative
[paired results](PAIRED_RESULT.md) remain in force.

Acceptance requires exact preservation of evidence across round trips,
abstention on ambiguous provenance, and explicit discrimination between
historical review and live authorization. Exhaustively enumerate small
proposal histories against a first-repetition oracle. Stop on convergence,
oscillation, repeated proposals, abstention and exhausted limits. Reject
stale records and out-of-order approvals. On removal, invalidate every
action in the old GOL impact set and require fresh qualification of the
entire recompiled successor. Use catalog tests without invoking any plugin.
These are contract checks, with no numerical or empirical acceptance claim.

## Host protocol

1. Start with an independently authorized result. In an environment with the
   matching host SDK, call `amarth.cooperation.catalog.select` on a scoped
   `CapabilityCatalog` with the exact ID, version, GOL symbol and operation.
   An absent provider leaves the result intact. The SDK and Vision retain
   responsibility for validating and executing the pinned pipeline step.
   Use `diagnose` for residuals and stability, `read` for missing variables
   in approved structured or document projections, `causal` for proposed
   mechanisms and heterogeneity, `scenario` for admissible interventions
   and `contribute` for candidate changes. These are selection hints. An
   operation declaration alone makes no claim about admissibility or quality.
2. Keep the results as immutable artifact references in
   `amarth.cooperation.evidence.Comparison`. Record the sources, assumptions
   and validity digest for each. The validity document must specify the
   question, roster, horizons, vintages and applicability limits. Only use
   `residuals` on an already aligned roster. A residual is descriptive.
   When separately authorized, reuse [scalar investigations](INVESTIGATION.md)
   through `amarth.study.review_follow_up` and attach the replayed review
   with `with_review`. Retain the report including all rival graphs and
   discriminating probes. No LI-ESKG read or external action is implicit.
3. Recompile both pinned recipes with the trusted GOL compiler under current
   authority. Compare the archived and freshly generated certificate bytes
   with `amarth.cooperation.impact.replay` for each generation. Use
   `Comparison.propose` for a structural or parametric candidate.
   On withdrawal use `Impact.invalidated_by` immediately, even if a
   successor cannot compile. The host must block reuse of those results.
   Once relinked, `withdraw` produces a candidate covering the full new
   order including any restored definitions.
4. Keep a single authenticated, serialized `amarth.cooperation.revisions.Cycle`
   per investigation, with immutable initial budget. Pass the approved
   lineage length including the baseline as prospective depth and charge
   every proposed action cumulatively, including rejected work. Replay
   GOL's RevisionWindow for admission. Fingerprint equality defines exact
   convergence at the head, oscillation at earlier approved generations
   and duplication at rejected ones. Different spellings with different
   compiler fingerprints remain bounded by the budget.
5. The host verifies every external receipt against the tenant, current
   authority and preceding cycle commitment. A qualification record must
   include the complete ordered action roster. Approval can only follow
   qualification. Publication records an already completed Registry
   operation under live GOL review and compare-and-swap. No method here
   writes a service, creates a credential or authorizes a decision. A
   copied branch can replay private calculations and cannot prove head
   freshness. The host must fence concurrent branches and budget resets.

## Evidence and limits

The local Python suite exercised eight tests, including all 256 length-four
paths over four fingerprints, stale and incomplete decisions, mismatched
catalog releases and a replayed two-graph Amarth study. A separate local
integration check compiled the following GOL recipe twice for each variant
with the working-tree `science_compile` example. Each action writes its name
suffixed with `x` as a scalar quarterly endogenous variable. Both providers
use version 1.0.0 and fixture digest `b` repeated 64 times.

| Action | Original expression | After removal |
| --- | --- | --- |
| base.feed | 1 | absent |
| model.solve | base.feedx | 1 |
| model.project | model.solvex | model.solvex |

Replaying the compiler output identified all three actions for invalidation
and both surviving actions for fresh qualification. No production withdrawal,
numerical requalification, Registry publication or cross-tenant authorization
was exercised. Bazel targets are
`//platform/amarth/tests/cooperation:cooperation_test` and
`//platform/amarth/tests/cooperation:catalog_test`.
