# Which booking would distinguish an ambiguous conditional result?

Private retrospective design on the already exposed triad regressions.
This extension measures the sensitivity of an analysis to **identity**
assumptions. It does not choose a causal graph, request real data, transmit
a ranking to LI or infer a probability of truth. No new holdout.

## Estimand and limits

Condition on a fixed roster of 24 bookings, their responses and the frozen
linker. A perfect external check of booking i would reveal whether the
receipt belongs to the index. The checked allocation is not the causal
effect. Charge one abstract check per booking, without an overhead, and
allow checks only within the entire authorized synthetic roster. No live
price or acquisition authority is assumed.

For a fixed response vector, map each empirical exposure vector to one
of four labels based on the complete-cohort contrast used in the original
experiment. The labels are negative, zero, positive and unavailable. Use exact binary64
zero, with no tolerance band or significance threshold.
Use the empirical difference of means for the sign. Preserve the refusal
if either group is empty. This is a question about the direction of a
computed statistic, without a significance claim. A slope of either
sign can arise from sampling noise even with the true exposure roster.

Use exactly the retained 128 ordered joint draws per environment with
their original multiplicities. Keep the 300 environments and identifiers
in original order. Require a consistent table for each occurrence.
Never omit identical tables of different multiplicity from the raw archive.

## Verification budget

For each pair u,v of vectors with unequal labels construct the positions
D(u,v) where they differ. For each distinct difference set require
sum(x_i for i in D) >= 1 with binary x. Minimize sum(x_i). A set of
checked positions separates the labels on the retained support if and only
if it hits every such difference set. Sufficiency follows by contradiction
from equality on all checked positions. Necessity follows by exhibiting the
unresolved pair. Deduplicate identical constraints only. An empty set of
constraints has cost zero and warrants no acquisition proposal.

Use SciPy's official HiGHS-backed milp, zero requested relative gap and
a five second limit per solve. Pin SciPy 1.18.1, the common worker and
single-thread BLAS environment. Accept the first optimal witness in the
pinned solver's order with sorted rows and original roster columns. Require optimal status
and recompute every binary covering inequality with integer arithmetic.
For a nonempty solution with cost k, verify an independent lower bound
by enumerating subsets of sizes below k on small profiles only. A timeout,
malformed certificate, fractional choice or incomplete cover withholds
the proposal. A returned optimum is one possible witness. Equal-cost
solutions need not query the same people. Never recommend one by field
name or assume a unique optimum.

## Independent qualification

Exhaustively check minimum costs for small panels of up to six positions
using a separate oracle. Compare each selected design to uniform sampling
without replacement of exactly the same number k. The expected unresolved
fraction over discordant unordered occurrence pairs, counting repeats,
is the mean of C(24 - |D|, k) / C(24, k). Report only over ambiguous
environments, plus counts and budgets for every environment, without
tuning or claiming a causal gain. No method observes correct allocations
before the designs are frozen. Weight each ambiguous environment equally, keep the full solver
failure count and withhold the aggregate if any such solve fails. Check afterward whether the true exposure
vector is in the sampled set, whether the projected truth has a witness,
and whether the surviving label agrees with the full true-assignment
contrast. Never infer the sign on unrepresented vectors. Record errors
and unsupported cases even when k=0. Outcomes are used for planning,
so this cannot validate independent downstream inference.

Every fitted pair score lies strictly between zero and one and the prior has
full support. The exact product law therefore permits all binary assignments.
If an unobserved booking remains, the all-zero assignment and its one-bit
change agree on the checks yet one lacks support and the other has it.
Consequently 24 checks are necessary and sufficient for **universal**
separation with the refusal class. The empirical budget only distinguishes
the archived alternatives. A short empirical plan never certifies a
direction under the complete law. Separately report the gap to 24.

## Input and disclosure review

Use the registered synthetic generator and the original blinded scoring and
LI/GOL transfer in one isolated BuildBuddy action. Require SHA-256 equality
with every complete binary stream of the earlier study. Reconstruct the
exposure at each ordinal from the complete three-record states and recompute
the empirical contrast. Verify results against the previous study's per-draw
tables independently in the evidence reconciliation. No model is refit on
study outcomes. No repeated Amarth or DoWhy fits are needed to price checks.

The planning function receives only 24 unique ordered pins, factual responses
and aligned occurrences. Commit all 300 designs before exposing allocations
to the grader. Reject missing, reordered or substituted data. Changing
private allocations while holding responses and observations fixed must
not change a single proposal. The parent is trusted. This is logical
separation in a synthetic benchmark, without hostile-process isolation.
The result inherits the entire input's restrictions and has no path back
to the linker, no acquisition credential and no production entry point.
The solver's comparison to random checks measures pair separation only.
Report complete-vector coverage, projected coverage, label disagreements
when the full truth is absent and missing projections separately, including
zero-budget environments.

Use the [SciPy MILP interface](https://docs.scipy.org/doc/scipy/reference/generated/scipy.optimize.milp.html).
The official solver supplies optimal status, dual bound and MIP gap. Reject
inconsistent evidence. The feasibility check alone cannot certify optimality.
