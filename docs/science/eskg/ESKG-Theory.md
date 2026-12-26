# ESKG v2 · Knowledge at an admitted cut

Specification for review. This extends [tenant memory](../../src/architecture/eskg-memory.md)
and its [research audit](../../src/architecture/eskg-research.md). It
specializes the joint scientific contract in docs/science/Contracts.md.
The mathematical results below assume complete finite inputs and the stated
operators. They give acceptance criteria, with implementation and distributed
enforcement still to qualify.

## Objects, claims and occurrence identity

Fix a tenant. A stable key K consists of tenant, issuer, immutable structural
kind and opaque identifier. Injectively map the full origin including owner,
installation, workspace, collection and local key. A Ref is (K, revision).
One Ref determines immutable bytes and obligations. Reject conflicting reuse
even after deletion. Separate identity of a record K, identity of an occurrence
in a source and equality of its referent in the world.

| Object | Denotation and minimum distinctions |
| --- | --- |
| Entity | A referable individual described by revisable claims. A mention denotes one located use of a descriptor. Homonyms can have different referents. |
| Identity | In a declared population and scope, a candidate partition Z of mentions into blocks plus any explicit unresolved status. Same block induces reflexive, symmetric and transitive equality on assigned members. Retain the joint assignment and revision through merges and splits. A decision to use one partition has separate authority and expiry. |
| Event | A particular occurrence with an instant or extent and typed participants. Two transfers of the same item between the same people can be distinct. A case trace projects occurrences with a partial order, retaining ties. |
| State | A time-indexed claim about a subject and property. Carrying a sample forward needs an explicit rule, boundary and expiry. |
| Observation | A source occurrence of sensing or reporting, linked to observer, feature, procedure, sampling support and result. The act can be established while the reported event is disputed. |
| Measurement | An observation result with property, scale, unit, raw value, instrument and calibration pins, uncertainty, detection limits and quality. Keep censored, absent and measured zero distinct. A conversion produces a derived value with its own mapping and input references. |
| Hypothesis | An addressable candidate assertion or model with assumptions, competitors, scope, supporting and opposing evidence, possible falsifiers and evaluation status. Neither selection frequency nor a high rank changes its epistemic type. |

A business definition D binds the complete GraphGolReference (tenant,
ontology, module version, exact source revision, generation, symbol key
and kind), issuer, compiled artifact digest, profile, capabilities,
verification evidence, installation and deployment. Use the existing
[Registry publication path](../../src/architecture/gol-registry.md)
and GOL validators. Validate the entire contribution set and each import
against approved pins. A missing producer cannot stand for an empty one.
Only GOL supplies nominal typing, predicates, rules, mappings, flow obligations
and proof semantics. Structural links can carry evidence without satisfying
a business predicate. Reject an unsupported profile before reading its data.
Preserve [v1](../../src/architecture/eskg.md) edge direction and provenance
without supplying conjectural roles or upgrading old symbols.

An assertion revision consists of its Ref, predecessors, operation, D,
signed predicate, epistemic type, context, role vector, typed values,
temporal record, source occurrences, assumptions, competing claims and
justification references. A line has one head at a cut. Independent
reporters have independent lines. A proposition key projects predicate pin,
typed argument content and context within a fixed environment and time slice.
It drops reporter and revision only when the predicate itself does not
mention them. Opposites differ in sign alone. Quote and endorsement differ.
A statement that a witness believes P licenses only that attribution.

An incidence key is (assertion Ref, declaring relation, role, ordinal).
Its value is an explicitly GOL-authorized typed literal, exact Ref or
declared stable reference whose
resolution to a Ref becomes a read dependency. Validate direction, arity,
required roles, multiplicity, aliases, endpoint types, units and order as
one tuple. Compare unordered roles as multisets while preserving every
citation ordinal. As agreed with the [data model](ESKG-Data-Model.md),
require contiguous zero-based ordinals within each role. Preserve original
terms, argument positions and role ordinals through GOL equality rewrites.
A literal alone introduces no walk vertex. A binary relation is the two-place case. A reference
to an assertion allows claims about that very report.

**Loss test.** Grouping incidences by assertion and reading the complete
role vector is a left inverse of encoding by unique incidence keys, given
the assertion header and declared shape. A tuple of arity k needs k entries.
The ternary populations {000,011,101,110} and {001,010,100,111} have
identical pair projections with counts and no common tuple. Joining all
pairs produces eight tuples in either case. Even named binary projections
lose this distinction. An unordered set also loses repeated equal targets.
A reified representation such as the [W3C n-ary pattern](https://www.w3.org/TR/swbp-n-aryRelations/)
can qualify by round-tripping occurrences, source-to-time pairing,
quotation, signs and obligations up to consistent identifier renaming.

Every evidentiary field binds a source revision, extraction pin and selector.
Examples include validated UTF-8 byte ranges, cells with headers, page
polygons with scale and rotation, sample ranges with channel and rate or
presentation timestamps with track and rational time base. Record transforms,
alignment uncertainty and shared roots. A graph value read using a legend
depends on both regions. Revoke the legend and the interpreted value loses
its release path. Original bytes and high-volume signals stay with their
owners. Equal bytes never confer shared permission.

## Two time axes and a live gate

Use the tenant commit and causally closed immutable publication vector
defined in tenant memory. Serialize commit with its rows and outbox.
For a complete admitted line at record cut r select the last revision
committed by r. Its record interval ends exclusively at the next successor.
Drop tombstones and only then test phenomenon time. A protected successor
cannot silently mask or resurrect an earlier accessible row. Require an
authorized retirement transition for the earlier audience or reject that
edit. Choose complete or expressly restricted partitions independently of
matches. Inability to establish required completeness stops the operation.

Use checked integer UTC Unix microseconds with POSIX leap semantics for
normalized instants. Preserve source clock, zone, precision, mapping and
uncertainty. Reject unapproved precision loss and comparisons across
unaligned clocks. A point t matches v iff t = v. A period [a,b) matches
iff a ≤ v < b, with explicit open end allowed. For s < e it overlaps
[s,e) iff a < e and s < b. A point matches that window iff s ≤ t < e.
Unknown time requires explicit undated eligibility. For a nonempty joint
set of possible clock realizations, certain means all and possible means
at least one. Quantify over the whole path or conjunction. With one shared
offset δ in {0,1}, events at δ and 1+δ can each occur at 1 but never together.
Reject a required certainty result if the realizations cannot be resolved.

Production, availability, phenomenon and record time are independent.
Freeze the recording cut known at the forecast origin and require all
inputs available then, including transformations. Amarth's closed point
window uses s ≤ t ≤ e directly, including a maximal instant. Deduplicate
by observation Ref when combining adjacent closed windows and retain window
membership. Pin bucket origin, sampling support and missingness.

| History | Required answer under unchanged grants |
| --- | --- |
| Record +P on [0,10), then replace by [5,15) | At 3 membership changes from present to absent. At 10 it changes from absent to present. Filtering time before head selection fails this test. |
| Add independent −P on [8,12), then withdraw it | At 9 return both signs then positive alone. Withdrawal asserts no opposite. |
| Correct only [2,4) of an original [0,10) | Atomically retire the original and publish [0,2), replacement and [4,10) with split lineage. Check coverage including any intended gaps and disjointness within this edit. |
| Revoke historical access | Refuse the required history under current authority, even with an earlier receipt. No new logical sign or public change count follows. |

## Conditional reasoning and evidence

A world w selects a compatible assignment to named alternatives, including
identity, clock and source assumptions. A claim with guard g is eligible
only where g(w) holds. Evaluate each world separately. Two exclusive
assignments enabling A and B respectively cannot jointly fire A ∧ B → C.
For each sign report existence or universality over a **nonempty**, complete
family when requested. Conflict means both signs in the same world and
slice. Opposite answers in separate worlds indicate disagreement. Infeasible
assumptions, exhausted enumeration and denied access are separate outcomes
outside the truth table. Independent binary choices may yield 2^d worlds
for d choices. Bound them before evaluation or refuse exhaustive claims.

Within one world and constant-membership slice, let B contain exactly the
signed atoms licensed by GOL's admitted input types. Let R be its finite,
positive grounded program over M possible signed atoms. Explicit negative
atoms are regular premises. The reference semantics is

```text
F₀ = B
Fᵢ₊₁ = Fᵢ ∪ { h(g) | g ∈ R and every premise of g belongs to Fᵢ }
```

Every strict step adds an atom. There are at most M such steps. Induction
puts each stage inside any closed superset of B, so the first stable stage
is the least closure. For P, membership of (+P,−P) yields 00 unknown,
10 supported, 01 refuted or 11 conflicting. With only ±P and no applicable
rule for Q, Q remains unknown. No rule follows from a permission failure.
This fragment requires a qualified GOL reader for the requested profile.
ESKG stores its results and asks GOL to verify them.

Keep all enabled groundings as alternative groups with ordered conjunctive
premises and all base occurrences. An acyclic first witness per atom
establishes derivability by induction. Checking base inclusion and saturation
independently establishes completeness by leastness. Checking equality of
enabled groups is an additional obligation. See [maintenance](ESKG-Incremental-Reasoning.md).

For supports AB or AC, independent fair roots A,B,C give probability
1/2 × (1 − 1/4) = 3/8. Adding path probabilities gives 1/2 and assuming
independent paths gives 7/16. Ten extractions from one report can add ten
citations without another independent measurement. Distinct instruments
may still share calibration error. Preserve root and dependence declarations
or withhold probability claims.

## Exchange with statistical and causal engines

LI-ESKG supplies a posterior over a declared population, variables,
constraints, conditioning roots and model with calibration, solver status
and approximation evidence. A probabilistic relation binds its role tuple,
random variable, event, support and joint model. A pairwise probability
cannot substitute for a coherent partition. For two equally likely bijections
of two mentions to two people, independent marginal draws collide half the
time. Preserve the alternatives unchanged.

Amarth owns structure and mechanism claims. Store family (including DAG,
CPDAG, PAG or dynamic system), endpoint marks, lag, latent and selection
assumptions, variables, units, regime and study inputs. Preserve a circle
endpoint. Separate candidate, identification argument or obstruction,
estimand, intervention, contrast, population, estimator, uncertainty and
simulation. For a fair bit X copied to Y versus a fair bit Y copied to X,
the observational joint laws agree. Setting X to one yields Y always one
in the first model and fair in the second. Association alone leaves this
contrast unresolved.

For U = (Z,S) and V = (G,θ), the joint contract's simple model has upstream
law q(U) = p(U|X), conditional prior h(V|U) = p(V|U,X) and remaining
likelihood L(Y|U,V) = p(Y|U,V,X). Omitting X in either conditional requires
an explicit conditional independence assumption.
Require disjoint stochastic contributions or an explicit replacement joint
model for overlap and selection. Define mη(U) as the integral of h times
L raised to η over an auxiliary V, with m₀ = 1. Weight upstream worlds by
q mη normalized, then draw V from h L / m₁. Require proper finite positive
normalizers on the required support. A zero conditional is a model conflict.
At η = 0 changing Y cannot change q. This cut is the default. Interior η
requires permission, a registered sensitivity grid and separate tuning.
At η = 1 cancellation gives normalized q h L. Allow that joint mode only
inside one reviewed evaluation with a common evidence manifest. Never use
a cohort selected by Z to produce an effect and then count that effect
as an independent label for Z. Changing IDs or retrieving it via a walk
does not break ancestry.

Compare tiny discrete models to enumeration at all three settings. For
uniform binary q and h, likelihood rows (1, 1/4) and (1/4, 1/4) give
upstream mass on U=0 of 1/2, 3/5 and 5/7 for η = 0, 1/2 and 1. In all
three cases the full conditional gives V=0 with probability 4/5 at U=0.
For compatible identified targets, combine conditional means and both
within-world and between-world variance. Report unresolved weight and
bounds or abstain when worlds differ in identification or estimand.
Keep simulation error separate. A [retrieval projection](ESKG-Retrieval.md)
can suggest which sources to inspect. Every new typed inference requires
fresh admission and its owner's checks.
