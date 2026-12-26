# Amarth identification

This is a target specification for the [study](Amarth-Causal-Theory.md).
A successful proof identifies a query **conditional on its premises**.
Keep feasibility, structural derivation, data support, numerical estimation
and permission as separate checks.

## Meaning and evidence

Let D(M) contain precisely the available population laws in model M,
indexed by measurement scope, regime and selection event. For proposed
class C and exact question Q, identification requires

$$
\forall M,N\in C,\quad D(M)=D(N)\ \Longrightarrow\ Q(M)=Q(N).
$$

At compatible laws d, the attainable set is
\(\{Q(M):M\in C,D(M)=d\}\). An empty set signals incompatible premises.
A singleton for a special d need not establish uniform identification.
Nonidentification of a distribution alone cannot settle every contrast
of that distribution.

Return one structural outcome per requested query and branch.

* A **functional** carries a typed expression and proof. Include every
  positivity, consistency and invariance obligation.
* An **obstruction** carries either two admissible models matching all
  available laws and disagreeing on Q, or a replayable negative criterion
  from a complete procedure for this exact class and target.
* **Unsupported**, **incomplete** and **invalid** distinguish a missing
  theorem or capability, an exhausted search and a malformed request.
  None supplies a negative theorem. Reject unknown capabilities before
  data access.

Attach independently proved bounds where possible. Label exact sets,
interval hulls, outer bounds and attainable values separately. No numeric
point result on abstention. A simulation is an independent typed request.

The proof header binds ordered intervention values and versions, outcomes,
worlds, observation events, population, law and family revisions, graph
marks, assumptions, domains, time scope, admissible support and rule set.
Use an acyclic expression graph with law leaves, typed assignment, rename,
product, sum over bound variables, conditional division and contrast.
Binders cannot capture free names. Reject cycles, extra free inputs,
incompatible units or regimes, unbound denominators, missing premises and
unsupported operations. Replay graph checks from immutable inputs, verify
each expression step and the final target, then enforce support at use.
Authenticate the bundle separately. A signature, a fitted model and the
name of an adjustment set cannot replace that replay.

## Positive discrete observational profile

Begin with finite variables, strictly positive population law, no selection,
acyclic causal structure and modular interventions. For a fully measured
DAG with independent noises, intervention removes the factors for X.
Induction in causal order gives the joint law of the remaining variables
as the product of their original conditional kernels at X=x. Marginalize
all except Y. If no member of Y descends from X, the ancestral mechanisms
are unchanged and \(p_x(y)=p(y)\).

In a DAG a path is active given W if no internal noncollider is in W and
every collider is an ancestor of W, including W itself. For admitted
acyclic directed mixed graphs (ADMGs) use m-separation with arrowheads
from both edge types. Trace the graph transformation and recompute
separation. Write a bar for removing incoming arrowheads, including
bidirected incidences, and an underline for deleting outgoing directed
arrows. Let \(Z(W)=Z\setminus An_{G_{\bar X}}(W)\). For disjoint
X,Y,Z,W and well-defined kernels the
[do-calculus](https://jmlr.org/papers/v9/shpitser08a.html) steps require
separation of Y and Z given X,W in the indicated graph.

| Graph | Permitted equality |
| --- | --- |
| \(G_{\bar X}\) | \(p_x(y\mid z,w)=p_x(y\mid w)\) |
| \(G_{\bar X,\underline Z}\) | \(p_{x,z}(y\mid w)=p_x(y\mid z,w)\) |
| \(G_{\bar X,\overline{Z(W)}}\) | \(p_{x,z}(y\mid w)=p_x(y\mid w)\) |

For a single treatment A in a DAG, a sufficient back-door witness W
contains no descendants of A and blocks every path entering A toward Y.
Equivalently under an explicit design, require \(Y(a)\perp A\mid W\),
consistency and arm support. Iterated expectation over W, exchangeability
within W and consistency in the assigned arm give
\(E[Y(a)]=\sum_w E[Y\mid a,w]p(w)\). Control W in A ← W → Y.
Conditioning on C or its descendants in A → C ← Y can open a path.

In A → M → Y with A ↔ Y, M intercepts all directed A–Y paths,
A–M is unconfounded and A blocks all M–Y back doors. The mediator law
under action is observed given A. Exchange observation of M for action
after setting A, drop the action on A with M fixed, then adjust the
M effect for A. This yields

$$
p_a(y)=\sum_m p(m\mid a)\sum_b p(y\mid m,b)p(b).
$$

Adding A → Y breaks the drop step. Lack of back-door adjustment alone
does not establish impossibility.

### General marginal intervention by fixing

For the unrestricted nonparametric semi-Markovian ADMG profile, preserve
bows. In a latent DAG projection retain directed paths with hidden
interiors and paths with arrowheads at both observed endpoints and only
hidden noncolliders inside as bidirected edges. A relaxation to a larger
model can preserve a universal formula while losing a valid negative
conclusion. Never infer the original class from a confidential graph
with nodes removed.

Use [nested kernels](https://arxiv.org/abs/1701.06686) and the
[corrected failure criterion](https://arxiv.org/abs/2307.03750).
For the distribution \(p_x(y)\), compute H as the directed ancestors
of Y including Y in the induced graph on V excluding X. Partition H by
bidirected connectivity in G[H]. For **each** district D restart from
the original graph with random R=V, fixed F empty, and kernel q=p(V).

1. Choose r in R outside D with no other directed descendant in its
   current district. Record r and the current graph revision. Let T be
   its other random nondescendants. Marginalize q to r,T given F and
   normalize over r to form \(q(r\mid T,F)\).
2. Divide q by this conditional, checking positivity. Move r from R to F,
   remove arrowheads into r and repeat. Eligible choices remain eligible
   when other vertices are fixed because reachability only decreases.
3. At R=D save the resulting kernel \(q_D\). Return
   \(\sum_{H\setminus Y}\prod_D q_D\) at x. Verify kernel scopes including
   justification of independence from fixed arguments outside H and X.
   Arbitrarily plugging unused arguments without that justification is
   invalid.
4. If stuck with R strictly larger than D, store H, D, prefix and R.
   For every remaining r outside D verify a distinct directed descendant
   in its district via both directed and bidirected reachability. This
   certifies failure of intrinsic reachability for the required district.
   In A → Y with A ↔ Y, A cannot be fixed for D={Y}.

Apply this negative criterion only to the exact marginal intervention
and unrestricted model above. Reject a hedge for an arbitrary subquery.
Use Figure 1 of the correction as a regression case where joint treatment
succeeds despite failure for a subset. For a conditional intervention
first use IDC to exchange eligible observations for actions by rule two,
keeping remaining observations in W. Identify the joint of outcomes and
remaining observations, then normalize on positive support. Do not issue
a conditional obstruction from a failed joint search before exchanges.
Extra experiments, restricted noises and counterfactual inputs change D
or C and need separate procedures.

## Ambiguity and selection

For a validated causally sufficient CPDAG one option is exhaustive legal
DAG extension with a proof of one functional valid across all branches.
Alternatively implement [ordered bucket identification](https://proceedings.mlr.press/v124/perkovic20a.html)
in its stated domain. For a selection-free MAG or PAG do not reinterpret
marks as an ADMG. Even a directed MAG edge may conceal confounding.
A [generalized adjustment](https://proceedings.mlr.press/r13/perkovic15a.html)
witness checks visible first arrows on every proper possibly causal path,
exclusion of possible descendants of non-exposure vertices on those paths
and blocking of proper definite-status noncausal paths. Failure rules out
that route only. Require separate class-wide rules for
[PAG identification](https://proceedings.mlr.press/v97/jaber19a.html).
Without a checked procedure retain the class and abstain. A partial search
cannot prove universal agreement.

For fair binary A and symmetric \(P(Y=A\mid A)=0.8\), a forward noisy
copy and reverse noisy copy yield the same positive law. The ATE is
0.6 or zero. Under exactly these two sufficient DAG orientations the
attainable set is {0, 0.6}. Its interval hull contains unattainable
points. Sampling more observations cannot distinguish these two models.
An approved randomization of A can.

A law conditional on inclusion cannot be substituted for a population
law. Require a separate recovery proof or return selected descriptions,
valid bounds or abstention. For example, with baseline W available in
the target, conditional exchangeability in the study, invariant conditional
arm means and study coverage of target strata, standardize those means
over target W. Reject if selection depends on response in a way that
invalidates invariance. A PAG permitting selection, a temporal summary,
a relational schema or a solvable cycle alone supplies no recovery rule.

## Mediation, experiments and partial identification

Define \(B(a,b)=E[Y(a,M(b))]\). Natural direct and complementary indirect
contrasts are B(1,0)−B(0,0) and B(1,1)−B(1,0). Their sum telescopes
to the total effect under composition. Require baseline W, consistency,
positive treatment and mediator support, treatment exchangeability for
both response families, mediator exchangeability for the controlled
outcome given treatment and W, and cross-world independence of Y(a,m)
and M(b) given W. Conditioning on M(b) and using these restrictions yields

$$
B(a,b)=\sum_{m,w} E[Y\mid a,m,w]p(m\mid b,w)p(w).
$$

Reject this route with an exposure-induced common cause of M and Y.
A controlled direct contrast sets the same m in both arms. A randomized
mediator draw is a separate policy. Neither silently replaces a natural
effect. General nested worlds require checked world merging and input
laws, otherwise remain unsupported. For a binary randomized instrument,
the ratio of outcome and uptake contrasts identifies a complier mean
effect only under relevance, independence of potential uptake and outcomes
from assignment, exclusion, consistency, no interference and monotonicity.
Always-takers and never-takers cancel and the uptake contrast is the
complier fraction. Reject a zero denominator and require weak-instrument
inference for weak uptake. See [Imbens and Angrist](https://www.nber.org/papers/t0118).

For binary treatment, complete target observations and bounded outcomes
[L,U], let p=P(A=1) and b=E[AY−(1−A)Y]. Under consistency alone the
sharp ATE interval is

$$
[b+(1-p)L-pU,\quad b+(1-p)U-pL].
$$

Assign each unobserved potential response its adverse or favorable
extreme. Mixing those allocations attains intermediate values. Equal
binary cells give [−0.5,0.5]. An empty arm still permits bounds.
Given only randomized binary risks r₁,r₀, joint success lies between
max(0,r₁+r₀−1) and min(r₁,r₀) by cell nonnegativity. Subtract from r₁
to bound individual benefit.

For finite unrestricted common noise, enumerate deterministic response
tables and optimize over their joint mixture simplex constrained by the
observed regime probabilities. A node with k states and s parent settings
has \(k^s\) tables. Counts multiply across nodes. Keep error independence
constraints explicitly or label the linear relaxation as outer bounds.
For linear objectives verify rational primal attainments and matching dual
limits for sharpness. A feasible minimizer candidate gives an upper limit
on the minimum. On exhaustion retain only certified directions. Require
positive denominators for conditional objectives and verified infeasibility
before declaring conflict. See [Duarte et al.](https://arxiv.org/abs/2109.13471).

## Verification budget

For n vertices, m edges and d districts, naive fixing scans cost
\(O(d n^2(n+m))\) graph work. Replay chosen steps and scan a stuck
residual in \(O(d n(n+m))\) with O(dn) recorded choices. Charge graph
validation, expression nodes, denominator checks, arithmetic bit lengths
and elimination cells separately. Dense elimination can grow exponentially
in induced width. A complete undirected CPDAG permits n! orders.

Compare tiny exact rational SCMs by enumerating interventions independently
and checking all valid fixing orders. Compare matched ID and IDC queries
against [causaleffect](https://github.com/santikka/causaleffect). Mutate
districts, endpoint marks, bound names, action sets, premise revisions,
denominators and regime leaves. Require rejection of malformed proofs,
including a valid proof replayed for another question. Keep evaluation
truth outside the worker. Measure false identifications, missed identified
cases, certified width, bytes, verifier time and exhaustion by family.
