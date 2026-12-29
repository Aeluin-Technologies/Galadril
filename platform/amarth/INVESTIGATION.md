# Scoped scalar investigations

A scalar run retains its v1 record projection for Analytics. New runs must also
carry a versioned dossier. An older projection remains historical evidence and
cannot stand in for a replayable dossier. This profile concerns admitted
scalar rows. It confers no licence to expose an observation, intervene, assert
a CAUSES relation or reuse a result across authorities.

## Contract before evaluation

Q is the requested contrast in the plan, with the exact treatment, response
and modifier bindings, sampling design, temporal resolutions, base duration
and sample cap. The target population is the selected complete cases, not
everyone in the tenant. A revision may change the window, structural
hypotheses and the evidence. It must keep Q and link to the authenticated
predecessor by its run key and document digest. This does not imply comparable
cohorts. A branch is not proof of the current head.

For scale s and graph g let I(s,g) be the ordered positions after alignment,
projection onto the observed nodes plus treatment and response, and deletion
of incomplete rows. Preserve a commitment to I and its size even on refusal.
Independent panels use the ordered unpivoted row indices, whose meaning is
bound by the input roster, panel order and sample cap. A full grid digest
alone cannot distinguish two different observation rosters.

Each proposal points to one scale, one declared graph and its assumptions,
the rival names, provider contracts and exact record offsets. Keep scope
and discovery records separate. Only a same-provider symbolic decision may
precede its numerical total. Retain refusals, estimates, interval endpoints
and diagnostics independently. Refitting or rejecting one explanation does
not erase another. No supplied graph means a documented unanswered question.

## Limits and rejection tests

The method verdicts report what the provider returned under the supplied
assumptions. They never assign probabilities to structures. A placebo or
sensitivity statistic without a decision rule is a diagnostic. Invariance,
transport in time, identity uncertainty and formal verification remain
unassessed in this profile. A requested measurement is a discriminator to
investigate, without a claim that it suffices to identify the contrast.

Before admitting a revision, reject a changed question or an unreadable
predecessor. Before persistence, reject an altered dossier, missing cohort,
wrong scale, stale commitment or changed record reference. Test that equal
numerical grids with different authorized input identities remain distinct.
A digest detects accidental substitutions only. The caller must enforce
authorization over the entire projection and verify the external GOL receipt.
A current read needs separate authorization. Distributed revocation and
independent scientific replication require additional evidence.

## Replaying a backdoor decision

For the additive profile keep the sorted DoWhy adjustment. Conditional
profile 6 records the joint conditioning set, including the modifier. The
modifier must be a parent of the response and cannot descend from treatment.
Within one tick or a simultaneous panel, its pre-treatment role is a declared
assumption. The data alone cannot establish that ordering. In both
cases reject descendants of treatment, missing, repeated or unknown nodes,
and require d-separation after cutting all outgoing treatment edges. Only
private single-child exogenous noise can be dropped. A shared disturbance
requires a different profile, as illustrated by the [finite intervention
regressions](native/inference/EXTERNAL.md). The structural test cannot
establish overlap, exchangeability or the accuracy of numerical estimates.

Apply the same checks to input bytes before signing and when reopening
the predecessor under the current authority. Earlier projections including
conditional profile 5 remain historical records. They lack the required
joint set and must be recomputed to start a new checked chain.

## Vision selection checks and cache reuse

Before cache lookup, Vision rejects repeated names within a state's
`scalar_names` and any scalar named `confidence` when the state already
supplies that field at the top level. Both would let one reading overwrite
another during projection. This check also applies to ordinary discovery.
Separate observations may still contribute to the same time bucket.

For a fresh investigation, Vision pins the ordered scalar roster before
analysis. Before writing a successful run, `study_summary` checks the
serialized report against that pin and the admitted request, then calls
`amarth.study.verify_selection` on the validated report and the same window.
It rechecks the window bounds, bucket duration and roster, rebuilds each
unshifted grid in plan order and compares the combined evidence digest.
After lag alignment it compares each proposal's scale, graph, sample count
and ordered complete-case position digest, including invalidated graphs.
Independent panels retain original record and unit positions through
filtering and truncation. A mismatch raises `GolDenied` in Vision before
publication, even if the report's own commitment was recomputed.

Investigation cache keys advance from generation 20 to 21. Discovery keys
stay at 19. A generation 20 success cannot satisfy a new investigation
lookup. On a hit Vision reauthorizes the signed success for the current
scope and key without refitting or replaying the stored selection. An
explicit predecessor still follows its own admission checks. Neither a
revision nor a cache key change rechecks the parent's original observations
or upgrades historical records.

The replay shares Amarth's projection code and checks the selection the
plan requires. It cannot prove which rows a provider consumed or reproduce
its estimates. The v1 Analytics projection and signed study remain on the
existing Vision path. [ESKG v2 recovery](../vision/science/README.md)
requires a separately verified dossier for the same study and tenant,
the original execution binding and live authority over the journal.
Selection verification alone grants no journal admission or write.

## Bounded planning on an authorized revision

The initial study remains reproducible without a history service. On an
explicit revision, Vision reads the named predecessor through GOL and
checks the exact run, scope, method contracts and question. It prepares
a private plan before observing any current outcome. No implicit latest
lookup, search across principals or fallback on missing authority.

* Select a compatible structural profile by estimand. A requested modifier
  requires the conditional profile. A missing modifier excludes that profile.
  At each graph and scale admit sample count, declared assumptions and the
  actual graph before invoking the provider. Preserve refusals. Never switch
  estimands after observing an estimate.
* Match the old and new hypothesis by name and full declaration. A change
  in structure, assumptions, activity or sampling design breaks continuity.
  Carry forward the prior proposal index and its unfinished check only for
  an unchanged profile. The index is meaningful only in the authenticated
  parent document. Never copy a fitted effect or use a prior as replication.
* For each pair of active rival DAGs, including explicit latent vertices,
  search the common observed variables for a marginal or single-conditioner
  d-separation entailed by exactly one graph. Enumerate smaller tests first.
  This bounded set has at most 726 contrasts per graph
  pair for twelve measured variables. Apply NetworkX on the full declared
  DAG. Neither a latent vertex nor an omitted variable is measurable.
  A separating graph implies conditional independence under causal Markov
  and suitable sampling. The other graph need not imply dependence. A
  future test requires independent data, a design and multiplicity control.
  Without a witness, report exhausted scope and suggest design review.
  Never conclude equivalence or schedule an intervention.
* Bind the plan, its version and source document to the child dossier.
  Recompute it on the host from the authenticated parent and requested
  plan before signing. When reading a child, only a fresh authorized read
  of both documents can verify the historical decision. No plan grants
  access and prior advice never serves as input to a later decision.

For an audit of A → B → C, call `replay_revision` separately on A → B
and B → C with the authorized key of each parent and the original bytes
of each document. The second check alone does not certify the first.
New revisions require a plan before fitting. Legacy documents without
a plan remain readable but cannot certify their incoming transition.
This replay checks the planning decision, not statistical replication.

Controls include marginal, conditional and observationally indistinguishable
rivals, a screened shared latent, an invalidated candidate, changed
assumptions, ordering, a substituted parent and recomputed false advice.
This profile uses the scoped causal history currently read by Vision.
It does not establish a canonical ESKG v2 transaction or grant write access.

## Revision planning v2 and the cost of a tie

For common measured vertices V, let D(k) be the unordered pairs in V and
conditioning sets in the remaining vertices of size k for which exactly
one graph entails independence. Keep all of D(0) if nonempty, otherwise
all of D(1). The bound is 66 marginal and 660 single-conditioner contrasts
per pair. Each contrast calls the separation oracle on both graphs.

An unambiguous contrast keeps the single witness. For two or more, return
an unranked set and no single choice. Lexical order serves serialization
only. Any bijective renaming must map the set onto the corresponding
physical contrasts including conditioning features and predicting graph.
Conditioner count is a design constraint. It does not measure acquisition
cost, power or utility. Do not select all tests or infer a joint error rate.
Predeclare any follow-up subset and control multiplicity separately.
Refuse oversized plans before fitting. Never return only a prefix.

The original v1 planner selected by lexical order. Six renamings of the
same four inputs changed which physical pair it proposed. An exploratory
prior-correlation control also lost power when the signal moved. Older
plans remain historical records. They cannot certify a v2 transition.
No observed correlations rank the v2 proposals.

## Private follow-up after observational search

Replay the authorized parent and child before considering an additional
measurement. Return the complete child with its original probes, every
rival, refusal and assumption intact. Do not change the signed v2 format.
This optional read-only review has no persistence or action authority.

For each active pair with reason `bounded_search_exhausted`, ask whether precisely
one graph excludes every directed path from treatment X to response Y.
Require both nodes measured in both graphs. Include hidden vertices when
checking reachability. Require scales equal to (1,), all declared lags zero
and no modifier. Skip other profiles.
Keep existing observational probes and all eligible pairs without ranking.

Under a modular acyclic SCM with stable background distribution and no
omitted causal route from X to Y, no path
implies equal response laws under perfect assignment to either level of X.
A path permits a difference but does not require one. Ask for independently
randomized, protocol-matched records at the two declared levels with
complete response ascertainment, provenance and an audited environment.
Require compliance, no interference, nonselective sampling and a fresh,
predeclared analysis with error control. Request a test of the mean
contrast only. Equal means cannot establish equal laws. A credible mean difference
challenges the no-path model **and its assumptions**. A null result need
not settle anything. Never act, infer power, select a winner or assert
equivalence from search exhaustion. Missing design, scope or authority
requires further review before acquisition or reuse.

An exact regression uses independent centered Gaussian disturbances.
In a chain, X has variance 1, M = X + U and Y = M + V with unit noise
variances. In a fork, M has variance 2, X = M/2 + W with noise variance
1/2, and Y = M + V. Both induce the covariance rows (1,1,1), (1,2,2)
and (1,2,3) on (X,M,Y). For a unit change in X the response mean shifts
by one or zero respectively. Independently test exact path cancellation
using M = X + U and Y = M - X + V. A directed path can coexist with
an invariant response law. These fixtures test logic, not discovery power.

## Private budget for one follow-up measurement

The proposed analysis is one two-sided test of the same mean difference
across a replayed set of graph rivals. Preserve every request and the complete
review. A single measured contrast may challenge several assumptions at
once. Never pay for it once per graph, extend this error rate to another
test or suggest that observing the mean identifies the graph.

Before seeing new outcomes, an authorized reviewer must bind the exact parent
run and both report byte digests to an independently registered design and
price schedule. Require an authenticated digest of the complete planning
input from outside the payload. This module cannot establish signature,
independence, approval, budget availability or revocation status. Its caller
must verify those conditions and recheck all grants on reuse. A change to
either report, the registered assumptions, costs or limits requires a new
review. Bind the independent environment, population, outcome units,
follow-up horizon and intervention protocol in the approved design digest.
A single child descriptor fixes all measured endpoints and levels. Refuse
pooling across descriptors. No acquisition, persistence, release or intervention follows.

The sole profile assumes a fresh fixed-size balanced randomization to the
declared levels, independent Gaussian observations with equal positive
within-arm variance, full ascertainment, compliance, no interference and
stable mechanisms. Register a positive minimum meaningful absolute mean
difference d and a conservative variance bound v in the matching units.
Do not estimate either from these reports. Exclude adaptive looks,
reused subjects, clustering, other contrasts and outcome-dependent stopping.
For d = 0 or an unbounded variance no finite budget is promised. A null
mean result can leave both explanations viable through path cancellation.

Use the existing pinned [statsmodels independent groups t-test](https://www.statsmodels.org/stable/generated/statsmodels.stats.power.TTestIndPower.power.html).
At standardized effect d / sqrt(v), alpha .05, power .80 and allocation
ratio one, require the smallest integer n per arm within the supported
numerical profile for which power(n − 1) < .80 ≤ power(n). Require at
least three per arm so the lower neighbor can also be evaluated. Decline
unsupported roots, nonfinite values and failed boundary checks. Report
the required total 2n and cost F + 2nc, with fixed overhead F and positive
per-unit price c expressed in the same integer accounting units. Check both
the total capacity and the budget without shrinking the study. Power refers to a true absolute effect at least
d and variance at most v. Rejecting zero establishes neither practical
importance nor a unique graph. A capacity or price deficit is a planning
result distinct from an unsupported mathematical design. No request yields no numeric quote.

Validate the two registered regression cases (33 and 1,587 per arm)
against the prior benchmark and the public power function. Test one-unit
deficits, repeated contrasts, substitutions and ineligible requests.
Retain existing observations, signed revision formats and all abstentions.
This read-only projection is experimental and unavailable to Vision.
