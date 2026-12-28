# Identification before estimation

This is a proposed acceptance contract. The archived results below are historical controls. No provider gains release authority or scientific qualification from this specification.

## Recovery map

| Git revision and source | What to keep | Gap to close |
|---|---|---|
| `34b7994fb`, `platform/amarth/src/amarth/estimation/dowhy.py:316–387` | Checked copy of the proposed DAG, raw identification call, actual adjustment variables, independent refutation evidence | Missing vertices, absent directed path, provider ValueError and missing numerical estimate all return None. Distinguish these before routing, including a zero total effect entailed by a complete graph. Validate the selected functional before the fit. |
| `aa21f85f1`, `platform/amarth/src/amarth/estimation/heterogeneous.py:187–233` | Explicit scalar pre-treatment modifier and conditional adjustment validation before LinearDML | This branch diverges from the field study. Preserve its guards during reconciliation. Require the exact target population, estimand and support receipt for estimation. |
| `34b7994fb`, `platform/amarth/PAIRED_RESULT.md` and `IDENTITY_STUDY.md` | Recorded paired design and outcome-blind synthetic identity sensitivity | Verify real assignments and identity contracts separately. The synthetic identities grant no permission or transport assumption. |
| `be07d8e0f871ea0895fe573a9b9db056e319d314`, `platform/amarth/native/{graph,inference}` | Bounded graph admission, fixing and rule-two traces, replay, binary bounds and exhaustive tests | Outside both `886ab416` and `34b7994fb`. Recover selectively with tests and graph dependencies. The private Rust proof does not parse a third-party expression. |
| Same revision, `docs/science/amarth/providers/Inference.md` and `benchmarks/science/amarth_inference/audit/` | Hash-pinned y0 panel, preserved exception keys and reproducible comparison recipe | Original host timings and verdict comparisons give no fresh BuildBuddy result and no formula equivalence proof. |

At `34b7994fb`, `dowhy.py:399–414` checks the conflict label only in strict mode. Require positive admission of a fully specified directed hypothesis for every scientific fit, including direct calls. A permissive descriptive route cannot supply a learned direction to a fit.

The historical three-node panel enumerated 64 graphs and six ordered treatment/outcome pairs. Of 384 ID queries, 325 positive and 59 negative verdicts agreed. Of 384 IDC queries, 212 positive and 84 negative verdicts agreed. The remaining 88 produced y0 KeyError, including 80 native functionals and eight native obstructions. The archived reproducer loses isolated vertices after cutting incoming edges. Require a lossless node inventory through each mutilation, including the empty graph. Preserve the failing unmodified provider and record any reviewed fix as a separate version. No dummy edges, exception-to-negative mapping or denominator reduction.

## Meaning of a result

For a fixed question q, premises A and authorized observed or experimental laws D, define the compatible model class C and identified set

    C = {m satisfying A and reproducing every law in D}
    I(q) = {q(m) | m in C}.

A structural causal model specifies assignments V_i = f_i(pa_i, U_i) and a joint noise law. Intervention replaces exactly the named mechanisms. Potential outcomes Y(a) refer to those same intervention versions. The unit, assignment mechanism and eligible population are part of the question. A selected sample law cannot silently stand in for the target law.

* Empty C means contradictory premises or data. Check detectable violations and report other compatibility assumptions as unverified. A finite sample discrepancy alone cannot establish that C is empty.
* Point identification requires one value across compatible models. A replayed functional is conditional on its full graph, premise and law profile. A generic model-class obstruction establishes absence of a universal functional. It does not imply every special observed distribution admits multiple answers.
* Partial identification records the set or enclosing bounds, the premise class, sharpness justification and support. An obstruction to point identification can coexist with useful bounds. An interval from sampling uncertainty has a different type.
* Nonidentification requires a replayable obstruction for the exact query or two compatible witnesses agreeing on all input laws and differing on the target. Failure of adjustment alone proves neither.
* An unsupported graph, incomplete authorization, incompatible provider, missing support, timeout, invalid certificate or arithmetic error has its own outcome. None can entail a scientific negative. Keep authorization denials opaque outside the authorized boundary.

See [Pearl on structural interventions](https://pubmed.ncbi.nlm.nih.gov/20305706/), [Rubin on randomization](https://doi.org/10.1214/aos/1176344064), [Shpitser and Pearl on the identification hierarchy](https://jmlr.org/papers/v9/shpitser08a.html) and [Shpitser's correction to the failure criterion, preprint](https://arxiv.org/abs/2307.03750). A hedge for an arbitrary subquery does not suffice.

## Admission and evidence

1. Bind the typed question, law source and version, complete vertex roster, roles, units, levels, graph family and endpoint marks, eligible population and weights, time zero, intervention strategy and comparator, follow-up, outcome window, assignment unit, dependence clusters, interference model, censoring, measurement, selection, observation revisions and identity branch. Record the hypothesis supporting each premise and how it can fail. Refuse ambiguous intervention versions.
2. Resolve a complete authorized projection before search. A filtered graph does not establish a causal sufficiency assumption. Never infer absence of an unobserved variable from a denied read. Bind the issuer, tenant, authority epoch, exact GOL contract, transitive input and selection dependencies, method and verification rule versions. Derive a separate question for each plausible graph or identity partition. Report sensitivity when their answers differ. Agreement on sampled values alone cannot establish a common functional.
3. Preserve a typed derivation with named kernels, fixed and random axes, domains, input laws, child expressions and exact rule premises. A provider returning only a string or naked estimate cannot certify identification. Replay from the original question using the Rust verifier for its fragment. Verify the actual adjustment or expression used by the estimator against the checked derivation. A separately reconstructed valid formula does not validate an unrelated fit.
4. Only a verified point functional can enter point estimation. Separately check empirical support, independence, effective samples, censoring and numerical validity. A bound can enter a bounds procedure with its own inference assumptions. Store estimate, sampling uncertainty, structural uncertainty, identity sensitivity, refutations and applicability separately. Keep the receipt conditional, immutable and bound to the exact inputs. GOL verifies declared obligations and transitions. Empirical assumptions remain contestable.
5. Reauthorize at publication and read through the ESKG owner, ordered with revocations. Corrections invalidate affected results and downstream uses. Reuse a structural derivation only if its semantic inputs and obligations still match and issue a newly bound receipt. Refit changed samples unless an exact update is independently validated. Never return causal results as independent evidence of identity.

## Method profiles

| Profile | Required evidence and result | Refusal or discriminating observation |
|---|---|---|
| Backdoor | For baseline W with no descendants of X blocking every backdoor path, compute P(y given do(x)) = sum_w P(y given x,w) P(w). Check the returned set including an explicitly empty set. | Reject a collider or mediator adjustment for a total effect. Seek the missing baseline common cause or randomized treatment. |
| Frontdoor | For mediator M intercepting every directed X to Y path, no open backdoor X to M and all M to Y backdoors blocked by X, compute sum_m P(m given x) sum_a P(y given m,a) P(a). Check mediator and exposure support. | A direct bypass or latent X–M confounding defeats this derivation. Try general ID before declaring obstruction. Seek mediator measurements or a controlled intervention. |
| Finite ID | Positive unselected joint law, modularity and consistency. Independent disturbances for a DAG or unrestricted semi-Markovian ADMG. Preserve bows. Replay the ancestor reduction, intrinsic districts, fixing order, parent scopes, products and sums or required district obstruction. | A partial orientation, selected law, extra experiment, restricted noise or unrepresented cycle is outside this proof. Never coerce a PAG into one DAG. |
| Finite IDC | For same-world P_x(y given Z), exchange z in Z only if Y and z are m-separated given X and Z minus z in the graph cutting arrowheads into X and directed edges out of z. Update X,Z after every exchange. Verify maximality, identify the resulting joint over Y and remaining Z, then divide by the positive event mass. | A failed initial joint need not obstruct the conditional. Refuse zero denominators. Do not equate conditioning on a post-treatment event with a baseline subgroup. |
| ATE, ATT, CATE | Define delta(w) as the difference of adjusted means at treatment and comparator. Under conditional exchangeability and consistency, average over the target baseline law for ATE, the treated baseline law for ATT, or the baseline distribution within a pre-treatment subgroup for CATE. Verify adjustment given that subgroup and overlap for each required counterfactual. | A post-treatment subgroup, missing target weights or unsupported strata require a different question. A marginal ATE certificate alone cannot authorize a CATE. |
| Binary bounds | Reuse `bounds.rs` for binary X,Y under consistency alone, complete target population and no interference. With p_ij = P(X=i,Y=j), sharp ATE limits are [−p_01−p_10, p_00+p_11]. Complete each missing binary response at its extremum. | Keep these distinct from graph-specific sharp bounds and confidence limits. Report no data separately. |
| Instrument and mediation | For binary randomized encouragement require relevance, exclusion, independence, monotonicity and stable versions before interpreting a Wald contrast as a complier effect. Controlled direct effects require a joint intervention. Natural direct and indirect effects require additional cross-world premises or a supported mediation theorem. | Weak instrument, mediator–outcome confounding affected by treatment or implausible exclusion require sensitivity analysis or a redesigned experiment. No automatic ATE or natural effect. |
| Counterfactual | Distinguish P(y given x), P_x(y) and P(Y_x given factual evidence). For an explicit validated SCM infer the posterior noise law given evidence, replace mechanisms and propagate the same disturbances. Label predictions conditional on the specified mechanisms. | A DAG and intervention marginals do not fix individual cross-world coupling. With independent randomized treatment, Y(0)=U, Y(1)=U versus Y(1)=1−U for a fair bit U yields identical arm risks and opposite individual predictions. |

For the archived finite Rust profile retain the limits of 16 variables, 65,536 cells and 8 million aggregate kernel cells. Dense scratch scales with cell count and work per kernel with cell count times axis count. Budget exhaustion is incomplete work. Compare the archived normalization tolerance of 1e−9 separately from the stricter new numerical acceptance threshold.

## LinearDML support in the conditional investigation

The version 5 conditional adapter uses the adjustment returned by DoWhy plus
the declared pre-treatment modifier. It checks d-separation for the combined
set after removing outgoing treatment edges. Treatment and outcome must refer
to the same authorized complete-case cohort. The production library supplies
the fit. The adapter checks whether a requested contrast can proceed to it.

Let R consist of conditioning columns with at least one repeated value.
For each observed joint value r of R, require

    min(X | R = r) ≤ min(control, intervention)
    max(X | R = r) ≥ max(control, intervention).

Use the whole sample if R is empty. Keep singleton cells of repeated columns.
This rejects deterministic XOR assignment even when each covariate alone
appears balanced. One entirely unique column cannot mask a violation on the
others. The treatment slope is per unit, scaled once by the signed change.
The [negative controls before the fix](https://app.buildbuddy.io/invocation/1304e506-5804-495f-b0dd-a208b6ab4664)
include both deterministic assignments and an absent endpoint in one cell.
The balanced control reverses a dose from 4 to 2 with mean effect −7.

The continuous profile checks the observed range. A cell containing doses
0 and 2 can pass a request for dose 1 without a single observation there.
The separate binary adapter therefore accepts only numeric 0 and 1 and
requires both arms in every checked cell. No multicategory claim follows.
Neither screen establishes within-fold support, effective sample size,
overlap given continuously varying covariates, independent units or outcome
observability. Replicated but sparse columns can force abstention.
Deduplication of the checked conditioning set leaves the provider's feature
and adjustment roles unchanged.
Keep the design assumptions explicit. Review support and missing outcomes
by arm before interpreting a fitted slope. Neither an unchallenged diagnostic
nor a fitted propensity certifies positivity.

## Longitudinal and cross-population questions

Follow [Hernán and Robins](https://pubmed.ncbi.nlm.nih.gov/26994063/) and [What If, part III](https://www.hsph.harvard.edu/miguel-hernan/wp-content/uploads/sites/1268/2024/01/hernanrobins_WhatIf_2jan24.pdf). Freeze eligibility, strategies, allocation, time zero, follow-up, censoring, outcomes, causal contrast and analysis before observing results. Include a mapping from every trial field to its observational counterpart as in the [2025 TARGET statement](https://pubmed.ncbi.nlm.nih.gov/40899949/). Do not use future adherence to select survivors at baseline. Count repeat eligibility episodes within the same unit as dependent.

For histories L_t measured before actions A_t, require consistency, sequential exchangeability, treatment and follow-up positivity and an explicit censoring model. In the complete-data discrete profile the g-formula for rule d averages E[Y given L_0:T, A_0:T=d] against the product over t of P(L_t given L_<t, A_<t=d). If prior treatment affects later confounders, a single static regression on all covariates is inadequate. A short observed window cannot justify cutting earlier latent dependencies. [Jahn et al., CLeaR 2025](https://proceedings.mlr.press/v275/jahn25a.html) establish graph-segment bounds under bounded direct and latent lags. Require evidence for the lag bound before applying that result.

For transport use a [selection diagram](https://ftp.cs.ucla.edu/pub/stat_ser/r400.pdf) and explicit source and target laws. In the baseline-only case, if Y is separated from population selection given W after intervention and target support is covered, standardize source intervention responses over target W. Otherwise abstain or bound the effect. The [2026 independent trial-emulation meta-analysis](https://pubmed.ncbi.nlm.nih.gov/42156120/) and its [erratum](https://pubmed.ncbi.nlm.nih.gov/42486622/) motivate reporting agreement by outcome and population. A reporting checklist alone provides no transport guarantee.

Three peer-reviewed extensions inform disabled profiles. [NeurIPS 2025 data fusion](https://proceedings.nips.cc/paper_files/paper/2025/hash/dd4e79c2228c43954cc074abf2f85a07-Abstract-Conference.html) motivates sensitivity frontiers when observational exchangeability and cross-source comparability can both fail. [Rossetto and Antonucci, PGM 2026](https://proceedings.mlr.press/v343/rossetto26a.html) give sharp bounds under query-induced order restrictions. Do not claim sharpness under additional graph constraints without rechecking attainability. [Raghavan, ICML 2026](https://proceedings.mlr.press/v306/raghavan26a.html) treats counterfactual input distributions. Ordinary observations and fitted simulations cannot be relabeled as such inputs. These are published results, with no independent implementation reproduction claimed here.

## Providers and isolation

* [DoWhy 0.14](https://pypi.org/project/dowhy/0.14/) is the locked Python provider at `34b7994fb`, [MIT](https://github.com/py-why/dowhy/blob/main/LICENSE). Preserve the checked backdoor adapter. [AutoIdentifier](https://www.pywhy.org/dowhy/v0.14/_modules/dowhy/causal_identifier/auto_identifier.html) exposes other routes. Admit frontdoor separately with explicit hidden-parent expansion only when it preserves the model, plus a verified functional and a matching estimator. Do not infer general ADMG or IDC coverage.
* [y0 0.2.11](https://pypi.org/project/y0/0.2.11/) is a BSD-3-Clause 2024 release. Reuse its isolated hash-locked research panel for ID and IDC differential evidence. Require source, distribution and node-preservation checks. Successful dispatch alone does not establish expression correctness.
* [Ananke 0.5.0](https://pypi.org/project/ananke-causal/0.5.0/) is a 2023 release. The pinned wheel contains the Apache 2.0 license at the root and in the distribution directory. Its metadata also includes a proprietary classifier. Resolve the conflicting classifier and review transitive licenses before any redistribution. Use [OneLineID](https://ananke.readthedocs.io/en/stable/ananke.identification.html) for marginal ADMG comparison only. Its older NumPy, pandas and statsmodels constraints warrant a [separate frozen CPU environment](../../../../benchmarks/science/amarth_inference/audit/ananke.in). The adapter checks isolated vertices, both edge sets and the fixed graph at the query boundary.
* Keep all differential providers test-only on BuildBuddy. Never weaken the main Python lock or maintain equivalent production search engines. Promote a single route per question profile after exact replay and independent qualification. Rust remains the bounded certificate verifier and the archived search remains a regression oracle.

## Proposed frozen qualification panel

Record the manifest, code and environment digests before running. Execute only on BuildBuddy at the exact candidate revision. Reproduce the original 768 keys first. Repetitions and provider variants do not count as additional questions.

Add 2,048 independent-of-provider queries from 1,024 binary graphs. Use five named vertices B,C,D,X,Y with W=(B,C,D). Enumerate masks 0 through 1023 in ascending order. Bits 0 through 9 toggle B→X, C→X, D→X, B→Y, C→Y, D→Y, B↔D, C↔D, X→Y, X↔Y respectively. Keep every vertex. Ask for the full Y distribution under do(X=1) and again conditional on C=1. These are distinct labeled questions with shared graph families, not independent statistical replications.

* Without X→Y, Y and C are unaffected. The two oracles return P(Y) and P(Y given C=1), including when X↔Y is present.
* With X→Y alone between the endpoints, all backdoors are blocked by W. Average P(Y given X=1,W) against P(W) or P(W given C=1) as appropriate.
* With both endpoint edges, use two witnesses. Let B,C,D be independent fair bits, ignore optional edges, let X equal a fair hidden bit U and let Y copy X in one model or U in the other, flipped independently with probability 1/5. Every observational cell is positive and identical across models. Both intervention risks at Y=1 are 4/5 versus 1/2, even conditional on C=1. Unused edges are permitted in this unrestricted profile. The witnesses disprove a universal point functional.
* This gives 1,536 positive and 512 obstructed queries by construction. For positive cases generate strictly positive finite laws by introducing one independent fair bit per bidirected edge. At each vertex with k effective parents including incident hidden bits, use probability (1 + sum of parent bits)/(2 + k) of one. Enumerate with rational arithmetic, omit the intervened factor and condition after summing out latent bits. Compare the resulting cell risks and normalization to both the analytic oracle and the verified functional. Reject nonfinite cells. Check every absolute error strictly below 1e−10. Use exact population laws rather than random sample frequencies.
* For the Rust sample adapter multiply the observational law by its graph-specific common denominator, the product of all five local denominators times two per hidden bit. This is at most 8 × 3 × 3 × 4 × 6 × 7 = 12,096. Supply exact integer counts in ascending axis order with the last axis varying fastest. These artificial frequencies provide no sampling precision.
* Complement symmetry can hide an evaluator that always returns 1/2 for unaffected Y. For every positive graph replay an additional asymmetric law using (1 + sum of parent bits)/(3 + k), with denominator bound 8 × 4 × 4 × 5 × 7 × 8 = 35,840. For both laws additionally probe X=0 and, where applicable, C=0, including their combination. Compare both outcome levels and check the conditioning mass. Keep the primary count unchanged. These are metamorphic checks on the same questions.
* Add separate controls for X→M→Y with X↔Y (frontdoor), the same graph with a direct X→Y bypass, and archived mask 13 with A→B→C and A↔B. In the latter the effect of A on C is obstructed while conditioning on B permits its exchange. Mutate the graph, query, levels, law, premise revision, fixing step, normalization event and authorization revision individually. Include isolated variables, empty support, malformed provider replies and cancellation.

Require all expected keys exactly once, 100% oracle agreement on the claimed profile, zero false point claims, zero arbitrary orientations, zero automatic causal promotions and zero accepted altered certificates. Report provider exceptions, omitted queries and unsupported profiles independently of agreement among successful calls. An unresolved failure blocks that provider on the affected profile. Archive graph and law digests, witness or exact cell values, provider versions and outcomes, checked derivations, stage costs, peak memory and failure records. Separately measure the ten-variable sparse identification budget of one second p95 on verified 8 vCPU and 32 GiB runners. Neither this deterministic panel nor a provider timing qualifies statistical coverage, operational publication or individual counterfactuals.
