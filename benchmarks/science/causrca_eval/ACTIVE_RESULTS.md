# One channel is not enough to repair a missing hypothesis

**Do not enable automated diagnosis.** The active rule asks the very same
questions as the historical challenge. The uniform control has lower
expected priced loss on these fourteen exposed hardware-in-the-loop runs.
The [earlier increase from two to seven wrong unique diagnoses](README.md)
and [negative open-set results](OPEN_INSPECTION_RESULTS.md) still stand.

## Inputs and audit

[Protocol](ACTIVE.md) frozen at ad5b3494a. Use only the registered anonymous
prefixes, same 104-edge expert graph, same expanded hypothesis family,
and one OTHER class in each arm. The initial prior is already conditional
on the shared graph. This is not a comparison of the raw-only ranking
against an enriched ranking. The binary inspection channel is simulated by
exact integration, never observed in the field. No random seed.

The planning and grading code was signed at
`c7ee2a709c3ae1864def28ed0a8a7313b88ab1e2`. The [initial attempt](https://app.buildbuddy.io/invocation/8b0f6a19-592e-46c8-a98b-69cef331b1b8)
ended with RESOURCE_EXHAUSTED, exit 34, no test verdict. Revision
`e9fb8312565f0459a2b60ab46151f6c3a7da0dfe` only changed the private
test size and requested 6 GB. This is a scheduling request, not a
measurement of peak usage. [BuildBuddy replay](https://app.buildbuddy.io/invocation/75b62cef-e5e5-4df9-a833-43ad925c34be)
ran the same sealed decisions, observations, prices, thresholds and scoring.
Use the explicit remote target
`//benchmarks/science/causrca_eval:active_replay` with test-result reuse
off. The grader rechecks all fourteen anonymous inputs and every possible
posterior before use of manipulated sets.

| Private artifact | SHA-256 |
|---|---|
| active.jsonl | 91aebdcdfcab9810c48581e6953db464a5bccbed682692f7dabbe5bfb7e70a2d |
| active_grades.jsonl | 08740aa24ce875f617adf7fbfb6351d3a73bc7621b552dba442f989330c41c73 |
| active_summary.json | eded0072a7f6379fa75798f92731057f79d4a60654c55e9a0c4516f7512ff1b9 |

## Paired decisions and risk

Risk and calibration are means over fourteen. Counts are expectations
over possible readings. No arm sees realized reliability. Net loss is
summed multiclass Brier plus realized price, averaged over runs. Equal
maximum posterior probabilities use the first canonical class for top-class
calibration only. The reported counts require a named class strictly above
one half. A change between two wrong answers is not a new error.

| True accuracy | Policy | Checks | Brier | Net loss | ECE | Correct | Wrong | Abstain |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| Either | Initial | 0 | .617316 | .617316 | .168398 | 0 | 0 | 14 |
| .8 | Challenge | 13 | .605793 | .615078 | .156279 | 4.8 | 1.6 | 7.6 |
| .8 | Uniform | 13 | .586853 | .596138 | .172319 | 4.8 | 1.2 | 8 |
| .8 | Active | 13 | .605793 | .615078 | .156279 | 4.8 | 1.6 | 7.6 |
| .5 | Challenge | 13 | .687786 | .697072 | .212106 | 3 | 1 | 10 |
| .5 | Uniform | 13 | .686395 | .695680 | .216389 | 3 | 1 | 10 |
| .5 | Active | 13 | .687786 | .697072 | .212106 | 3 | 1 | 10 |

At .8 the active policy covers 45.71% versus 42.86% for uniform. All
additional coverage is wrong in aggregate. It corrects no committed
initial mistake. There are none under this prior and decision threshold.
The nominal active net loss improves on no purchase by .002238 but
exceeds uniform by .018940. At .5 purchasing is worse than abstaining.

## Where the difference comes from

This is a post-grading diagnostic. No eligibility rule was changed.

| Support of the true set | Runs | Initial summed net loss | Active | Uniform |
|---|---:|---:|---:|---:|
| Named | 10 | 6.73333 | 6.37554 | 6.37554 |
| Missing, other candidates present | 3 | 1.90909 | 2.23556 | 1.97040 |
| No named candidate | 1 | 0 | 0 | 0 |

An independent enumeration found **no unique positive maximum**. In the
eight single-rival and four fourteen-rival families all offered channels
tie. In the ten-rival family, four channels present in four rivals tie
above the channel common to all ten. The first maximizing alias is always
the historical challenge. Thus this sample cannot demonstrate an
improvement from optimized channel selection.

All ten supported truths tie under the two paid rules. In six cases there
is a single named set, and any member induces the same experiment. Four
more have fourteen sets with seven containing each queried channel.
Two omitted truths have just one named rival. All candidate channels then
have identical model likelihoods. Tie-breaking cannot distinguish them.
Actual memberships under the omitted truth differ. Each contributes
about .11883 excess priced loss against uniform. The remaining omitted
truth with ten named sets contributes about .02751. The no-candidate
case assigns probability one to OTHER and earns zero loss without
locating anything. Keep it in the denominator.

The model assumes a yes probability of one half under OTHER. The grader
uses actual membership under that missing truth. This difference is
intentional and demonstrates the risk of a collapsed outside class. The
result does not isolate a universal defect of the active criterion.
One reading also puts a hard ceiling on resolution. For at least three
named sets the largest possible named posterior is at most
0.8 / (0.8 + 2 × 0.2 + 0.5) = 8/17. All five such cases necessarily
abstain under this profile. A better probability score cannot remove
that ceiling. Distinguish omitted rivals and their measurement laws
before considering any further deployment.
