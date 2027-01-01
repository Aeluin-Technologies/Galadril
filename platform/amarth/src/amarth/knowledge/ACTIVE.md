# Active review of an admitted causal question

Experimental, test-only. No default, RPC, plugin registration, identity update
or production wheel entry point. The kernel cannot grant access, spend a
live budget or certify a mechanism. [Review protocols](../../../../../benchmarks/science/causal_memory/PATHS.md)
and [industrial comparison](../../../../../benchmarks/science/causrca_eval/ACTIVE.md)
specify two different targets and populations.

## Contract

1. A trusted host freezes a scope (tenant, investigation, estimand, revision,
   snapshot), the original analysis and its full authenticated lineage. Expose
   mutually exclusive worlds with positive masses, a total partition mapping
   worlds to the actual question and a finite price ceiling. Provide explicit
   omitted-model alternatives where support is uncertain.
2. The public capability roster contains no subject data. Resolve each menu only
   after current read and release decisions. No capability is required. Each
   option must describe an observable binary answer, a price, the likelihood
   of yes in **each** world and its canonical provenance families. Withhold
   unsupported or out-of-domain menus. Missing information, unauthorized
   access and negative evidence have different meanings.
3. Amarth preserves the autonomous analysis, prices eligible questions,
   asks at most one at a time and replans after each reading. Every step
   records the prior plan, the offer, evidence and revised uncertainty.
   A baseline with no net-positive action incurs no acquisition. Controls can
   force a legal alternative only in the pure replay kernel. Paid histories
   retain their full cost. Repeated, inconsistent or impossible histories
   fail closed. Disagreement with positive joint likelihood is preserved.
4. The host must authenticate every answer and its link to the offer, model
   and snapshot. An observation cannot reuse a conclusion, transitive
   dependency or source root. Distinct roots alone do not establish
   conditional independence. Shared calibration errors or dependent records
   require a joint model or a single admissible reading. No causal inference
   can be recycled as an independent identity signal.
5. Refresh access for every contributing method before each transfer and
   disclosure. Invalidate the entire trace on a relevant revision or withdrawal.
   Rebuild from the new admitted cut. Never move a posterior, reading or tariff
   to another scope. The caller must fence revocations at commit, preserve
   spent budget across retries, and supply current credential and digest
   bindings. Local checks do not provide distributed transactions.

Potential roles are a GOL constraint limiting admissibility before pricing,
a versioned ESKG observation, an LI partition already marginalized into
worlds, or an independently measured Vision or provider response. This is a
generic port. No service is assumed available. The scientific comparison
uses the existing Rust test peer. It must match flat delivery on the same
normalized scenarios. Neither delivery is independent replication.

## Retaining an investigation under changing rights

The test-only host implements both method admission and `permits_lineage`.
Bind them to one authenticated caller. After validating the baseline,
every admitted menu and each new answer, Amarth supplies the method,
result digest and union of roots and transitive ancestors for every input
so far. The tuple is prefix-ordered. A catalogue without calibration needs
its own evidence even when its offers are not purchased. A calibrated menu
uses the existing joint attestation. Neither contributes a likelihood term.

Check each binding against the original authorized scope and the current
resource state, including the complete menu, response value, price and
model revision. Never infer the closure from returned, visible rows. Resolve
the expected obligations independently. Hidden, missing or changed inputs
must fail the whole check. The host owns the completeness of the declared
graph and the admission of each read before returning its bytes. The domain
does not authenticate a digest or roll back an incurred charge.

Use `retain` inside the trusted service to keep one result. `read()` accepts
no replacement principal, scope, revision or list of sources. Every read
requires both permissions for every method and a positive decision on
the entire lineage for both actions. It never issues another observation.
A concurrent or reentrant read is refused immediately. An authority error
or refusal permanently invalidates the handle and its aliases. Restoring
rights requires a new analysis with fresh admission and existing budget
accounting. `investigate` is the immediate disclosure path using the same
checks. Treat its returned value as a one-read view, never as a cache key
or a grant for another principal.

This is pull-time invalidation under single-owner custody. It cannot recall
bytes already handed out, detect an unobserved revoke-and-restore between
reads or serialize a final release against concurrent external revocation.
External publication still needs a durable authority fence. The
[isolated live control](../../../../../tests/e2e/ESKG_AUTHORITY.md)
exercises private rechecks through Gateway and SpiceDB. It does not activate
the policy or qualify the canonical study journal for delivery.

## Objective and proof obligations

Let T be the requested target and p its current distribution. Under summed
[Brier loss](https://journals.ametsoc.org/view/journals/mwre/78/1/1520-0493_1950_078_0001_vofeit_2_0_co_2.xml),
the Bayes act is p and the risk is 1 minus the squared norm of p. For
a binary response A let s be its predictive probability of yes and
j the vector of joint masses P(T=t,A=yes). Marginalize over all worlds
sharing a target **before** calculating gain. Conditional expectation and
the law of total variance give

    gain = E ||P(T | A) - p||² = ||j - s p||² / (s (1-s)).

At s=0 or s=1 the posterior is constant almost surely and gain is zero.
An irrelevant split of nuisance worlds has zero value. Subtract the quoted
price once. Stop on nonpositive value. Exact fractions give deterministic
tie handling. This is a one-step Bayes decision under the stated likelihoods.
Two individually uninformative questions can be jointly informative.
A fixed pair can outperform this policy. Brier risk and abstention loss can
also rank the same two policies differently.

For any possible answer, multiply each world mass by its likelihood and
divide by the strictly positive sum. This preserves normalization and
cannot introduce new support. With strictly positive likelihoods the
support is unchanged. An observation with zero predictive mass invalidates
the model for that history. Each accepted step consumes a positive price
within remaining credit and a disjoint nonempty lineage. After at most 16
readings the policy stops. For W worlds, Q offers and H earlier answers,
a replan takes O(W(Q+H)+Q log Q) rational operations plus validation of
bounded provenance. The WQ input matrix is capped at 65,536 cells. There
is no graph enumeration by this kernel. Generating worlds can itself be
exponential. The river example removes only arcs that no simple local path
can contain. No general scaling result follows.

## What counts as a causal conclusion

The bridge to the earlier exact planner binds the full question, reviewed
records, graph support, applicability and calibration to one cut. The
conditional DAG forecast concerns existence of a path. Even probability
one says nothing about cancellation of effects or unobserved mechanisms.
The original adjustment certificate remains separate. Local objections
block the bridge. Latent confounding requires a richer identification
analysis such as [Jaber et al.](https://proceedings.mlr.press/v97/jaber19a.html).
Cross-domain use requires explicit [transport assumptions](https://proceedings.mlr.press/v31/bareinboim13a.html).
Neither is inferred from agreement. These are mathematical checks and
executable finite tests, without a machine-checked proof of this Python code.

## Optional two-inspection planning

`TwoStep` binds a scope and autonomous evidence digest to a loss. It
requires point likelihoods for each retained offer. A point likelihood
can describe a fallible report. It does not certify the reliability of
that report. Missing bands and non-point intervals make the offer
ineligible. Malformed supplied calibrations fail validation. This mode
cannot be combined with the separate sensitivity profile. Without an
explicit request the original policy remains unchanged.

For target probabilities p, use either R(p) = 1 − Σ pᵢ² (summed Brier)
or R(p) = min(1 − max pᵢ, a) (unit error and abstention price a).
Use the same units for the tariff and the chosen risk. The trace exposes
probabilities. The decision benchmark abstains at equality. With h
accepted answers and d = 2 − |h|, minimize remaining loss by

    V₀(h) = R(p(h))
    Vd(h) = min(R(p(h)), min_j [price(j) + Σ_y P(y|h,j) Vd−1(h,j,y)]).

Only positive-mass branches enter the sum. Each feasible continuation
fits its own remaining credit and lineage exclusions. For a fixed first
reading the two branches can be optimized separately because exactly one
will be taken. Induction therefore gives the same minimum as enumerating
every feasible tree under this model. Prefer stopping at equal loss, then
fewer expected readings, then sorted keys. A zero standalone gain does
not rule out a useful pair. The full prefix counts toward the limit.
Recheck authority at each transfer and replan from the realized answer.
A stored branch prediction grants no permission.

The kernel bounds WQ² at 65,536 on the admitted point menu. This bounds
the likelihood work in rational operations. It does not bound bit cost,
remote latency or world generation. Revocation can prevent a planned
purchase. A misspecified support, correlated errors or miscalibration
can reverse the nominal advantage. See the [locked comparison](../../../../../benchmarks/science/causal_memory/PAIR.md)
and [retrospective results](../../../../../benchmarks/science/causal_memory/PAIR_RESULTS.md).

## Scarce reviews across incidents

[The industrial comparison](../../../../../benchmarks/science/causrca_eval/TRIAGE_RESULTS.md)
evaluates an alternative ranking on each prefix. A shared, unit-cost cap
permits a different decision from the sequential inspection model above.
The host owns the common authorization cut, comparable utility scale and
training provenance. The pure allocator only computes marginal inclusion
probabilities for an offline comparison. It cannot authorize execution,
guarantee realized benefit, identify a physical cause or validate a repair.
A revoked input invalidates the batch because every seat can affect another
case. Never reuse shares over a changed roster or spend by drawing each
case independently.

For the single uniform boundary lottery only, `review_counts` integrates
the realized number of seats in a subset of that same admitted roster.
[The conditional audit](../../../../../benchmarks/science/causrca_eval/OPPORTUNITY_RESULTS.md)
uses this distribution to isolate subsystem mix from individual review
value. All outcome-informed bounds stay in the private benchmark grader.
Neither subsystem labels nor observed gains enter the host decision.

## Last-state support audit

For an unfiltered recency ranking, [chronology](chronology.py) checks
whether later publications mask a strict predecessor in the same admitted
event history. A masked channel justifies checking candidate completeness.
It does not establish a fault, an onset time or a positive expected
value of reranking. Preserve the initial ranking and treat both readings
as one source. Invalidate the pair on a revised prefix or loss of access.
[The paired industrial replay](../../../../../benchmarks/science/causrca_eval/CLOCK_RESULTS.md)
recovered one joint diagnosis with the graph and also exposed two
first-lead regressions without it. Keep this policy offline.

## Randomized follow-up streams

[Monitor and allocator](sequential.py) are test-only. Their
[design](../../../../../benchmarks/science/causal_memory/WIND.md) assumes
one complete row per paid read and one fair randomized bit per row. The
question is whether the intervention changes any measured response.
Neither mechanism weights nor the number of agreeing sensors are a
likelihood of causation. A mechanistic prior changes capital shares only.
The procedures never issue adjustment certificates.

For each local path let τ be the first threshold crossing, infinite if
there is none. Let b be the block size. All streams must admit a full block.
The fixed decision is 1{τ ≤ b}. Each recycler first pays min(b, τ).
Residual budget equals the sum of nonnegative savings b − min(b, τ).
Each subsequent successful read consumes one residual unit. Exhaustion
removes one eligible stream without spending. A crossing is absorbing.
Thus work terminates, spending stays within the common cap, and all
fixed rejections survive pathwise for that same mask and time convention.
This preservation includes false rejections. It cannot establish better
accuracy or protect against a changed prior.

Per-bin KT wealth after a zeros and b ones equals
`(2a)! (2b)! / (2^(a+b) a! b! (a+b)!)`. The product across the four
disjoint bins of a sensor equals its sequential wealth. The
[independent reader](../../../../../benchmarks/science/causal_memory/wind_oracle.py)
recounts midranks from prior values and compares scaled integer sums for
all three masks. A forced first-passage mismatch must fail grading.
These are mathematical arguments and executable checks, not a machine
proof of the Python implementation.

Use only a fixed, authorized roster. Each paid read changes the opportunity
set of every stream. A withdrawn observation or revised protocol invalidates
the entire comparison. The iterator contract assumes immutable local order,
no lookahead and no hidden acquisition charge for exhaustion. There is no
live capability, identity feedback, cross-tenant cache or grant in this
experiment.
