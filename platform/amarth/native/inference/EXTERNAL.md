# External identification witnesses, profile 1

This profile evaluates scientific providers outside the main interpreter.
It is private. Keep both authorities separate. The host authenticates the
exact question, graph, law, premises and provider reply. The kernel checks
whether an explicit witness is valid for this question. An algebraic proof
cannot establish empirical premises or grant publication.

## Certificate boundary

Accept the marginal, strictly positive, finite, unselected, unrestricted
semi-Markovian ADMG fragment of the [existing kernel](README.md).
A graph with only directed edges can enter as the ADMG with an empty
bidirected edge set. Preserve every vertex. Never reinterpret a PAG,
a partially observed projection, a time series or an IDC question as
this target.

[Ananke OneLineID](https://ananke.readthedocs.io/en/stable/_modules/ananke/identification/one_line.html)
can supply a sequence of pairs (district, fixing order) on success.
The question already fixes the complete, scoped set V. For each block
require a nonempty district D with distinct members and an ordered
permutation of V minus D. At step i the random set R starts at V.
Recover the conditioning set R minus the descendants of the selected
node in R, including the node itself among its descendants. Remove that
node exactly once. Never permute the supplied steps. Recover the claimed
ancestors from the union of districts. Run the existing independent
verifier on the resulting proof before admitting any functional. It checks
actual ancestry, exact districts, disjoint cover, conditioning and legal
fixing at each step. No order search or completion of missing steps.

A Boolean refusal supplies no obstruction certificate. Require independent
Rust obstruction verification for a negative conclusion. The [y0 API](https://y0.readthedocs.io/)
returns an expression or no expression. Retain its symbolic answer as a
provider observation. It is not a nested fixing trace. Do not execute a
printed formula or substitute a native derivation as a certificate of that
formula. No proof promotion upon agreement of decisions alone.

## Mandatory regression for an apparently successful answer

Take the binary chain W → M → X → Y with W ↔ X and W ↔ Y. Each row gives
the Bernoulli success probabilities, with independent uniform disturbances
and independent fair latent bits A and B. The second W is deterministic.

| Law | W | M | X | Y |
|---|---|---|---|---|
| 1 | (1+2A+4B)/8 | (1+2W)/4 | (1+4M+2A)/8 | (1+2X+4B)/8 |
| 2 | A OR B | (1+3W)/5 | (1+4M+4A)/10 | (1+4X+4B)/10 |

Replacing the assignment of X and averaging the last column over B gives
risks (3/8,5/8) and (3/10,7/10). Enumerating the four latent states yields
the two positive observed frequency tables in [orders.rs](src/tests/orders.rs).
Conditioning on X instead gives (11/32,21/32) and (3/11,101/140).
In law 1 the observational risk difference therefore overstates the causal
contrast by 25%. This is a fixed counterexample, not a population error rate.

For either value m, form K_m(x,y) = Σ_w p(w)p(x | w,m)p(y | w,m,x).
Setting M blocks the directed chain into X. W is a collider on the remaining
path X ↔ W ↔ Y. Normalizing K_m over Y gives the interventional response.
Require both levels under both interventions from native identification
and the external fixing order M,W,X for district {Y}. Reject the DAG
shortcut even with the correct pins. The scalar adjustment profile must
abstain on the expanded graph. That limitation of the profile cannot be
reported as a general obstruction to identification.

## Prospective comparison

Use the [frozen five-node panel](../../../../docs/src/science/amarth/identification.md)
with the 1,024 marginal questions P(Y | do(X=1)), one per mask, primary
law offset 2. Restrict all providers to identical inputs and preserve
the complete denominator including 256 obstructed questions. This is
a regression on a known family. No tuning or independent holdout claim.
Compare unmodified y0 0.2.11, Ananke 0.5.0 and native bounded replay.
Keep the separate three-node conditional comparison unchanged.

Require 100% verdict agreement with the exact reference, no exceptions
and independent replay for all 768 positive Ananke fixing orders.
Require both event probabilities from the imported proofs to agree with
exact arithmetic to strictly below 1e-10. No negative or invalid order
may produce an estimate. Include adversarial mutations and a frontdoor
case where the order matters. Retain the raw decisions and witness data.
Measure cold setup, warm adapter time and memory separately. Report
boundaries and differences in runtime, without selecting a method on
timings alone. The six repetitions of the three-node panel are unrelated
to the denominator. Pin each environment, use single-thread numerical
libraries, no GPU, offline BuildBuddy tests and a 900-second action limit.

No change to the main Python dependency lock, service route, intervention
authority or historical proofs. GOL must bind provider identity and version,
the original typed question, source revisions, law, premises, certificate
and the replay verdict under the same authorization cut for external use.
An aggregate receipt for another panel cannot stand in for this one.
