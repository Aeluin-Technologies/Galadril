# Can an independent measurement history repair the triad likelihood?

Exploratory extension after the [negative support replay](SUPPORT_RESULTS.md).
Use the same exposed 300 development environments, 100 in each
[registered profile](TRIADS.md), the same blinded LI/GOL streams and
the original score, prior, full truth and outcome definitions. Freeze
this design before its first replay. No holdout or service qualification.

## Design

For each environment create 48 earlier independent bookings. Discard
their identities and supply only counts of agreements by edge and field
to every arm. Simulate the same Ewens(1) identities as in the target.
Conditional on the identities, measurement bundles use independent
8, 16, 32 alphabets as before. Use the existing public development key
and length framing with history-v1, target profile, decimal environment,
decimal historical booking, then identity or field with decimal edge.
Historical bookings never reappear in the evaluation panel. No current
target identifiers, assignments, outcomes or regime labels enter the
measurement estimator. Each arm gets exactly 48 × 9 historical bits
and the 24 × 9 current bits. Report the extra collection and processing
cost separately. Never infer permission to collect a real history.

* In the transport comparison, use the same measurement rates as the
  target. The unchanged, unadjusted LI law ignores the historical bits.
* In the stale comparison, use damage on direct fields for a stable
  target, damage on bridges for a direct-damage target and stable fields
  for a bridge-damage target. Couple historical randomness by retaining
  the same seeds. The estimator receives the same input schema and no
  hint of staleness. A stale correction is an explicit negative control.
* Fit the historical rate of each edge separately. Do not select among
  the two historical panels, fit on current labels or tune the estimator.
  Varying the hidden mechanism labels on a fixed observed history must
  leave the estimates unchanged.

## Likelihood and scope of correction

The marginal probability of equality is 1/2 for each of the three edges
under this prior. A mismatch on an alphabet of size k has probability
(1 − 1/k) × (1 + d)/2 when d is the redraw rate on that edge. Estimate
d from 2 × observed mismatches / (48 × sum over k of (1 − 1/k)) − 1,
projected onto [.01, .99]. Count boundary estimates. For each profile
report mean estimates and RMSE against the known historical rates
after freezing. This identifies an edge-level rate only under the
specified randomization, missingness and prior. It does not say which
endpoint supplied a wrong value.

In a matching state the likelihood ratio against a nonmatching state
for one field equals k(1 − d) + d on agreement and d on disagreement.
Multiply each complete LI state weight by the product of those ratios
at estimated d over the corresponding ratios at .20, only for edges
whose endpoints are equal in that state. Renormalize all five states
together. This transports the known measurement change while keeping
the original fitted logistic approximation error. A rate of .20 leaves
every state unchanged. This ratio avoids counting current measurements
twice. Never multiply three marginal posterior probabilities. The
calculation is a private downstream sensitivity analysis on authorized
synthetic projections. It supplies no new LI revision or GOL receipt.

The estimated rates are fixed within one environment. The conditional
assignment law factors across bookings only under this plug-in model.
It does not integrate a shared uncertain rate separately for each
booking. Resampling paired environments retains the entire independent
historical fit and target together, so repeated-history variability
enters comparisons. This gives no individual posterior interval for the
unknown rate. Shared production sources would require a separate joint
model and assumptions about transport, drift and overlap.

## Endpoints

Freeze all predictions before joining any true assignment. The primary
development comparison is the original minus adjusted **01 binary Brier
loss**, averaged within each target environment and then across 100
environments with direct damage. Require the paired lower endpoint
above .02 for a practically useful gain in this exposed profile.
Report every other comparison including stale history as exploratory.
For each profile and method retain all 100 environments. Report paired
Brier change, complete-assignment coverage at the same distinct-table
count as the original sample, mean omitted mass, link precision, recall,
false merges, refusals, bias and RMSE on conditional answers and
all-environment capped loss at unit effect. Reuse the [original](README.md)
symmetric threshold, mandatory full cohort, Amarth and direct DoWhy
checks and no-overlap policy. Rotate execution order by environment.
Each method gets at most one fit from each provider per environment.
Charge loss one for missing effects. A study failure withholds the run.

Use the original paired comparison routine with 10,000 resamples and
central 95% intervals, seeded with history-v1, target profile, bootstrap.
Report mean timing and worker counters. The same historical measurement
change can harm a new target. No correction is activated automatically.
