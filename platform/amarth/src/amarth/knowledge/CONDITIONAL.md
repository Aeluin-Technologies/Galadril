# Conditional acquisition under an uncertain instrument model

## Qualification contract

Extension to the offline [nominal review](ACTIVE.md), after the [adverse
diagnostic findings](../../../../../benchmarks/science/causrca_eval/ROBUSTNESS_RESULTS.md)
at eb024cd90. Do not revise previous protocols, rank channels on scored
cases, train on outcomes, change the nominal default or enable any service.
This is a proof and contract qualification. Use no prior labels, new sample,
reserved population, benchmark reranking, live authority or physical reading.
Keep all counterexamples. A passing result means conditional validity only.

Freeze these obligations before implementation. Compare exact fractions
with an independent vertex enumeration on all 648 small boxes specified by
the separate reviewer (six intervals in three worlds at three contamination
levels). Check zero support, tiny mass, repeated values, permutation,
monotonicity and equality at the stopping boundary. Check the authorized
loop against the unmodified nominal behavior, a harmful decision despite
positive priced Brier gain, a safer competing question, missing calibration,
invalid provenance, revocation and no purchase. Include a history where
forgetting uncertainty on a previous answer changes a purchase. Inspect
both replies and accumulated costs. Verify the decision trace independently
of observed labels. These deterministic checks do not estimate average
utility, coverage or calibration on any population.

## Model and action

The decision target is a partition of the current worlds. Keep all support
and every nominal forecast fixed. Choose a named class only above one half.
A correct verdict costs zero, an error one and abstention one half. A
designated outside class cannot be issued. Charge every acquisition once
in the existing Brier units. Do not price diagnostic loss in those units.

Require separate, strictly positive worst-case conditional gains for
diagnostic loss and priced Brier loss. Among feasible actions meeting both
constraints maximize the former, then the latter, then prefer the lower
price and finally the lexicographically first key. Keep the unaltered
nominal gain for the selected offer separate from both conditional bounds.
Stop on missing support for the history or no qualifying question. The
first criterion targets decisions. A pure probability update may have
scientific value elsewhere. A pair of checks useful only together can be
missed. This design makes no claim to optimal sequential planning.

The initial weights range over (1−e)p + e v for any probability vector v
on the admitted worlds. The host chooses e before seeing readings and
must justify its applicability. The declared intervals of yes probabilities
contain the nominal rates and form a Cartesian product across instruments
and worlds. Given a world, the answers are conditionally independent.
Provenance separation alone does not establish this assumption. A common
calibration bias requires a joint model or withholding the affected offers.
The host must attest the prior, world ordering, scope, charge, selection
process and calibration on the same immutable cut. The policy must never
interpret absence, withdrawal, denial or a contradiction as a negative bit.

## Conditional bound

For world i let [a_i,b_i] bound the likelihood of the observed history.
Multiply the appropriate endpoints for every reading. For a negative
reply the interval is [1−upper,1−lower]. Do not apply a fresh contamination
model to the nominal posterior. Given the history, keep the forecasts
after no and yes fixed at their nominal values. Compute the worst expected
one-step gain g_i in world i by the affine endpoint rule in the earlier
[audit](../../../../../benchmarks/science/causrca_eval/ROBUSTNESS.md).
Only the proposed reading is priced at this step.

Stop if (1−e) sum p_i a_i + e min a_i is zero. Otherwise the least conditional
gain over all allowed weights w and history likelihoods l is

    min sum w_i l_i g_i / sum w_i l_i.

To test a candidate x minimize the numerator minus x times the denominator.
Let d_i(x) be the smaller of a_i(g_i−x) and b_i(g_i−x). The resulting function

    F(x) = (1−e) sum p_i d_i(x) + e min d_i(x)

is strictly decreasing by the positive minimum denominator. Its unique zero
is the sharp lower bound. Bracket it on the sorted distinct gains by binary
search. Between consecutive gains all minimizing likelihood endpoints are
fixed. The contaminating vertex need not be fixed. Take the smallest of
the ratios for all point masses, reusing two weighted sums. This costs
O(W log W) rational operations and O(W) additional space for W worlds,
without enumerating histories, subsets or corners.

For any single compatible law, subtract each child loss from its parent
loss and charge the actual fee. Conditional gains telescope in expectation
because each child forecast becomes the next baseline. There are at most
16 readings. Thus the rule preserves both expected criteria relative to
stopping if the law, scope, model, independence and execution assumptions
hold throughout. It need not preserve an individual correct decision.
The guarantee does not cover changed instruments, model expansion,
selective missingness, denied or aborted disclosures, latent identification,
or misspecification outside the declared set.

The finite derivation uses [contaminated priors](https://www2.stat.duke.edu/~berger/papers/berliner-contaminated.pdf),
[fractional optimization](https://doi.org/10.1287/mnsc.13.7.492) and the
[conditioning distinction at zero lower probability](https://bellman.ciencias.uniovi.es/~emiranda/belief-updating-final.pdf).
Stopping at a possible null history is a conservative policy decision.
No reading yields a causal certificate or a release authorization.
