# Which diagnosis should receive graph advice?

Lock **one retrospective comparison** before computing the new allocations.
Keep all prior benchmarks and failures. The 100 HIL fault runs of the
[pinned causRCA release](../causrca/lock.json) have already contributed
to public aggregate controls. These are separate fault scenarios on one
machine, with supplied diagnosis times. This cannot qualify a field
deployment. No production recordings, simulated label readings, new
thresholds or search over policies. No identity data or plugin changes.

## Counterfactual advice available at diagnosis time

Keep the [official workers](README.md) and their time cuts. Start with
the complete autonomous TimeRank ranking A on a prefix. A consultation
costs one unit of incident-specific review. Use two separate providers.

* G keeps the order of A within two groups, first the already ranked
  non-alarm direct parents of any active alarm, then all remaining entries.
  Use the full supplied expert graph. No invented cause or removed rival.
  Deduplicate edges. Require equal rankings through the flat transport
  and the ESKG Rust peer delivering the relevant candidates. Disagreement
  or a reader refusal fails the study. Neither channel is a second vote.
* P is the original official expert ranking on the same prefix and graph.
  Score it separately. Never choose between G and P using validation or test.

G and P are alternatives to A, never corroboration. Record the unmodified
full-coverage controls on every case regardless of the selective rule.
An expert call is one graph-informed ranking for one incident. The graph
itself is shared. Budget refers to those calls, not distinct new physical
measurements, CPU parity, or a fee for repeatedly acquiring a fixed graph.
Offline replay computes all potential rankings to score counterfactual
allocations. No claim of realized compute savings.

## Frozen rule

Use the repository's existing split, 72 training runs, 14 validation and
14 test. Keep joint scenarios intact. Verify disjoint (system, scenario)
and unchanged prefix bindings. Fit once, on training labels only. Report
both later partitions with the same code, weights and decision rule.
No tuning between them. The policy sees the anonymous timed prefix and
its autonomous answer, never source system, scenario, expert inputs,
evaluation labels, future events or expert rankings. Do not rank cases
across tenants or unrelated authorization cuts.

Use the existing final alarm state reader before expert access. No active
alarm or an ambiguous state makes a case ineligible for selective review.
Stratify eligible cases into one active alarm and multiple active alarms,
distinguishing one constraint from potentially competing constraints.
For each provider and stratum, estimate the paired gain in AP@3 over A.
First average the runs of each contributing training (system, scenario)
within this stratum, then average the scenario means with equal weights.
Estimate the probability of strict improvement separately by the same
procedure on indicators. An absent stratum supplies no forecast.
This is empirical transfer, without a confidence certificate. Source
shift can make it harmful.

For each evaluation partition pool its 14 authorized cases into one batch.
At capacity K, assign up to K incident reviews to the greatest strictly
positive estimated gains. No purchase with a missing or nonpositive
estimate. Integrate equal gains by sampling the remaining seats uniformly
without replacement. This maximizes the sum of forecast gains by exchange,
as in [Okati et al.](https://papers.neurips.cc/paper_files/paper/2021/hash/4c4c937b67cc8d785cea1e42ccea185c-Abstract.html)
for loss-based triage. The guarantee concerns the supplied scores only.
For r seats among t tied cases each marginal probability is r/t. Additive
expected scores need only those marginals. No random seeds.

## Comparisons

Primary descriptive contrast is test **MAP@3 of selective G minus uniform
G at K = 7**, half capacity. Use the same actual number m of consultations
uniformly drawn from all eligible cases. Also draw m uniformly among only
the positive-forecast cases to isolate ranking from filtering. Report all
K from 0 to 14 for both providers, including the hindsight maximum using
actual positive gains among eligible cases at the same cap as a diagnostic
upper bound only. Never select a winning capacity. Include no review and
full provider controls. Report by subsystem at K = 7 using the same pooled
probabilities. No significance claim on three evaluation scenarios.

Use the existing AP definition with denominator min(number of manipulated
channels, 3), assigning zero to an empty ranking for this all-run comparison.
Keep an empty ranking as an abstention and report coverage. Record top-one
membership recovery, corrections, regressions and complete-set recovery in
three ranks. A wrong-to-correct top channel need not recover a joint cause.
Record expected purchases, MAP, and Brier loss of the strict-improvement
forecast on eligible supported cases and selected cases, plus predicted and
observed improvement rates. Keep empty denominators explicit. Record graph
delivery times separately. Preserve prior negative results. No promotion
of this policy, no causal identification or repair effectiveness claim.

The archive custodian may read the entire pinned release. Restrict its
training fit to the stated partition. Seal a separate networkless planning
action without the archive, graph or evaluation expert responses. Verify
its complete output and regenerate the prefixes before opening the evaluation
labels for grading. Worker and custodian trust remain explicit. Release
aggregates only.
