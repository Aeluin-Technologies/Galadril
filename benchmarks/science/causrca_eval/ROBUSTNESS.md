# Does the question survive a misspecified outside class?

## Scope frozen before the additional calculation

Follow-up to [ACTIVE](ACTIVE.md), PR #312 at
`430a6c6ca096760aa4b8a54c184f7a1a37294b5b`. The adverse results and the
cohort composition are known. This is a retrospective, label-free analytic
audit of the mechanism behind an existing decision, not a new experiment
on the fourteen outcomes. Preserve all earlier protocols, scores, decisions,
and disabled policies. Use no other population, new response, intervention,
training, screening threshold, optimization over channel choice or service.

Read only the ordered anonymous planning tables whose released digest was
`91aebdcdfcab9810c48581e6953db464a5bccbed682692f7dabbe5bfb7e70a2d`.
The planning action already has a separately frozen, pre-label input stream.
The audit may regenerate the exact table from that stream, checking bytes
and the registered SHA-256. No reader of the archive, grades, labels,
per-case outcomes or later observations in the scoring action. Publish only
aggregates by number of named rivals n and number k including the chosen
channel, plus the total number with no question. Preserve all fourteen
panels. Do not treat repeats within one scenario as independent evidence.

## Contrasts

Condition on the registered first question. Freeze the original prior
prediction, negative and positive posterior predictions, and every tie
before varying the evaluation distribution. Preserve sensitivity and
specificity 4/5 for a membership reading. The chance of yes for a named
rival is 4/5 or 1/5 according to membership. The nominal response probability
for OTHER is 1/2. For a mixture of omitted mechanisms with unknown membership,
any yes probability between 1/5 and 4/5 is possible. This interval follows
from the stated reading law, not from observed accuracy. Cases with different
accuracy, a missing response, or no common reading law require different
assumptions. No admissible range can be inferred from mere agreement.

Compute the signed expected gain of buying exactly this bit instead of
stopping. Positive means a reduction in loss.

1. Summed multiclass Brier, including OTHER, less 1/100 per purchase.
2. As a separate diagnostic compute unpriced unit error with abstention
   loss 1/2. Keep the existing named-class threshold strictly above 1/2.
   OTHER is never a named diagnosis. Do not convert a Brier price to a
   diagnostic loss, nor infer clinical or economic utility from this convention.

For each endpoint report the nominal gain, attained minimum and maximum
under uncertain OTHER with the prior distribution held fixed, the worst
single-world gain and the smallest contamination fraction at which the
lower bound becomes nonpositive. Evaluate all mixtures of the prior with
an arbitrary distribution on the same worlds. Give zero for a nonpositive
initial lower bound and null if no crossing exists through one. No choice
of contamination fraction is made. Include a no-question stratum at zero
cost and zero gain, outside all purchase counts.

Count strictly positive lower bounds on each endpoint and their intersection
at the original prior. A positive probability-score bound with zero decision
gain is only a potential informational benefit. A nonpositive lower bound
does not establish that the real question is harmful. The calculation offers
no execution permission and cannot authorize a different channel or prior.
Independently recompute from the frozen predictions using direct distances
to each one-hot target. Exact rational agreement on all reported cells and
the input pin is mandatory. An incomplete or inconsistent delivery is a
failed audit, never an abstention.

## Basis and limits

For world i the fixed prediction has gain g_i(t) equal to the negative-reply
gain plus t times the difference between positive and negative gains. Each
extremum is at an endpoint of the allowed response interval. Writing L for
the weighted lower bound and m for the lowest individual lower bound, the
lower envelope at contamination e is (1-e)L + e m. The same corner of the
box minimizes both terms and a point mass attains m. This remains exact
for a partition of worlds into common targets. It changes if forecasts,
stopping, costs, support or joint constraints on rates change.

The motivation comes from [proper scoring rules](https://sites.stat.washington.edu/raftery/Research/PDF/Gneiting2007jasa.pdf),
[contamination neighborhoods](https://doi.org/10.1214/aoms/1177703732)
and [decisions with composite hypotheses](https://proceedings.mlr.press/v147/schwaferts21a.html).
The finite calculation here concerns frozen forecasts. It is not a robust
posterior, a causal identification theorem, an estimate of real noise or a
proof of improvement in the field.
