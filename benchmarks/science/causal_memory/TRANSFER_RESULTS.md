# Does an older measurement improve a river direction decision?

**The primary criterion failed.** When current flow order was available,
Amarth's guarded policy requested nothing. It reproduced the prior's 23
correct, one error and one abstention on 25 pairs. Both losses were 0.06.
The paired improvement, both resampling endpoints and both delete-one
extrema were zero by construction. There were 16 components and no
informative components. A degenerate interval here says nothing about
equivalence on new basins.

[Design](TRANSFER.md) signed in `73ccf4aa0`. Code signed in `39f19ddfd`
(tree `09b7f472f1f1cba5c83b112766d547a0ec028da1`). The decision rule,
projectors, score reader and two independent reconstruction programs were
sealed before calibration. The [first release](../rivers/README.md) is
attributed to the providers listed there. The paper describes manual review
of topology built using multiple sources and its
[physical comparator](https://arxiv.org/pdf/2503.17452) in sections 3.1–3.3.
This experiment conditions on adjacency and uses only the pairwise part of
that comparator. It cannot establish effect identification or demonstrate
full causal discovery.

## Paired results

All 25 East pairs stay in every arm. One current week and two historical weeks
were unavailable. There were 22 complete pairs, 10 first-to-second reference
directions overall and no provider failure or transport refusal. PCMCI gave a
single direction on seven current pairs and was ambiguous on 17. Raw controls
below are hard decisions. ECE uses ten bins on direction-one probability.
Brier is the two-class sum, and priced Brier adds .01 per attempted query.

| Initial information | Policy | Attempts | Correct | Wrong | Abstain | Coverage | Loss | Brier | Priced | ECE |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Lag | Prior | 0 | 4 | 3 | 18 | .28 | .48 | .497188 | .497188 | .082500 |
| Lag | Always | 24 | 20 | 3 | 2 | .92 | .16 | .286437 | .296037 | .184800 |
| Lag | Nominal | 24 | 20 | 3 | 2 | .92 | .16 | .286437 | .296037 | .184800 |
| Lag | Guard | 24 | 20 | 3 | 2 | .92 | .16 | .286437 | .296037 | .184800 |
| Flow | Prior | 0 | 23 | 1 | 1 | .96 | .06 | .099611 | .099611 | .073133 |
| Flow | Always | 24 | 23 | 1 | 1 | .96 | .06 | .134769 | .144369 | .105653 |
| Flow | Nominal | 21 | 23 | 1 | 1 | .96 | .06 | .135182 | .143582 | .103002 |
| Flow | Guard | 0 | 23 | 1 | 1 | .96 | .06 | .099611 | .099611 | .073133 |

Each buying arm paid for two missing replies. Raw PCMCI gave 4 correct,
3 wrong and 18 abstentions. Current order alone yielded 23, 1 and 1.
Historical order alone yielded 20, 3 and 2. Equal counts can mask
different individual decisions. On the 22 complete pairs, all paid lag
arms gave 19 correct and 3 wrong vs 3 correct, 3 wrong and 16 abstentions
without purchase. All flow policies gave 21 correct and one wrong. Complete
pair priced Brier was .50213 vs .27264 for lag prior vs any purchasing
policy, and .08900, .13895, .13806 and .08900 for flow in table order.

### Attribution

* All three lag purchasing policies took the same actions. They repaired
  three errors, preserved four correct decisions, and changed 16 abstentions
  to 13 correct and three wrong. Thus coverage rose while the error count
  stayed at three. Calibration deteriorated. On every complete pair, their
  hard decision was exactly the old order. The current order alone already
  resolved all three initial errors. No selective advantage is demonstrated.
* No flow policy changed a single hard decision. Guard avoided a .043971
  priced penalty vs nominal and .044758 vs always. The nominal penalty
  comprises .035571 gross degradation and .0084 in charges. This protects
  an existing strong baseline without improving it.
* Descriptive decomposition after grading, no retuning. On the 22 complete
  pairs, both weeks agreed 20 times and were jointly wrong once. On both
  disagreements the current order was correct. With PCMCI open the nominal
  update reduced the probability of the correct proposal from .921687 to
  .516892 on disagreement. Those two cases added .909042 to the **sum**
  of Brier losses. Agreements removed .019759 in total under nominal,
  leaving +.889283 divided by 25. Treating agreement as an independent
  validation of the mechanism would also have reinforced the shared error.

## Why the policies differ

Bavaria yielded 157 disjoint pairs, nine components and 151 complete cases.
Greedy balancing assigned a single large component (109 pairs, 105 complete)
to estimating priors and eight components (48 pairs, 46 complete) to
the instrument. Each flow stratum had **zero** examples of an incorrect
current order on the instrument side. The probability of confirming an
incorrect proposal is entirely smoothing there, with range [0,1]. It is
unsafe to interpret the estimate of 1/2 as observed reliability. Deleting
the single prior component gives the smoothed empty estimate, which
coincides with the lag-open prior. Zero prior sensitivity in that stratum
does not establish stability.

| View and stratum | Prior n | Instrument n wrong / right | Nominal net Brier gain | Lower net Brier gain | Lower decision gain |
|---|---:|---:|---:|---:|---:|
| Lag unique | 23 | 5 / 9 | .361364 | .026571 | .138889 |
| Lag open | 82 | 16 / 16 | .380625 | .260725 | .375000 |
| Flow same | 14 | 0 / 9 | .028156 | −.154097 | −.236111 |
| Flow opposite | 9 | 0 / 5 | −.001605 | −.064949 | 0 |
| Flow open | 82 | 0 / 32 | .018905 | −.089313 | 0 |

The exact arithmetic check reproduced 50 rational entries, ten purchase
bits and all 40 corners counting multiplicity. A second implementation
independently reproduced 256 outcome fields across the two populations,
the control counts and the paired primary statistics. These checks cover
arithmetic conditional on the supplied data. Neither establishes statistical
independence, completeness of the world model or deployment readiness.

## Cost and provenance

| Stage | Wall ms | CPU ms | BuildBuddy |
|---|---:|---:|---|
| Bavaria fit and signals | 6213.26 | 5913.58 | [train](https://app.buildbuddy.io/invocation/4639c5be-3d1a-4fc7-b530-09a3f936ce4b) |
| East current | 851.19 | 832.73 | [current](https://app.buildbuddy.io/invocation/9acc4048-bf55-4c85-8a46-702a461afe22) |
| East historical replay | 131.25 | 30.58 | [history](https://app.buildbuddy.io/invocation/f526dd6d-df25-4a92-83ee-28205d5e366a) |
| East label release | 1.23 | .73 | [reference](https://app.buildbuddy.io/invocation/7107aa73-233b-41d7-b50e-31cd4fef1163) |

| Operation | n | Median ms | p95 ms | p99 ms |
|---|---:|---:|---:|---:|
| Current order and PCMCI | 24 | 31.729 | 56.458 | 59.635 |
| Historical read via flat table | 23 | .019 | .037 | .101 |
| Historical read via ESKG peer | 23 | 2.494 | 7.792 | 42.709 |

Tail ranks use nearest rank, so p99 is the maximum. All 23 delivered East
orders agreed byte for byte across carriers. The peer uses separate
synthetic revision contexts for real measured signs. This verifies faithful
transfer through a local process. It cannot measure persistent graph value,
a live authority, steady-state service latency or a contribution from GOL
or LI. No arm is enabled. No other held-out population was substituted.

## Reproduce the frozen comparison

Use only the authorized BuildBuddy execution environment. Do not fetch
the release into the workstation. Use the same signed source tree throughout.
Run one test target at a time under `//benchmarks/science/causal_memory`
with a single attempt. These targets are manual. The public release fetch is
the only projection step that needs external networking. The trusted projector
can see the full product, including labels. Each East test receives only its
declared projection. This is role separation at runfiles level with a trusted
coordinator. A malicious administrator could still look ahead.

Check the parent revision and tree, child label and successful result.
Retrieve the allowlisted private test outputs, verifying CAS byte counts and
SHA256. At each step sign their digests, the new decisions and the preceding
commitment before submitting the next role. Retain all costs including paid
nonanswers. Handle a refusal by stopping without producing a score.

| Test target | Private output | Coordinator operation |
|---|---|---|
| `transfer_train` | `train.tsv`, `policies.tsv`, two training signal logs | Reconstruct the five policies independently, then seal both inputs |
| `transfer_current` | `current.tsv` | Save `plan(policies, current)`, including both responses |
| `transfer_history` | `history.tsv` | Reproduce the sealed plan and save `predict(plans, history)` |
| `transfer_reference` | `reference.tsv` | Reproduce both seals and call `score(plans, terminal, history, reference)` |

The pure functions in [transfer_score.py](transfer_score.py) take bytes.
Every role also returns CPU and wall nanoseconds followed by input digests
in its cost log. Times exclude upstream projection, imports and transport to
the coordinator. Process CPU excludes child peers. Journal latency includes
process startup. Generating every answer for matched replay is distinct from
the number of purchases a deployed policy would request. The latter remains
an offline counterfactual.

### Scope of the guarantee

The guard tests an envelope for **binary replies**. The sensitivity ranges
do not establish transport. Even perfect calibration on responsive pairs
does not bound loss on the entire roster.

Suppose a latent binary reply exists, its model remains inside the envelope,
and the only additional failure is censoring. Write G for the gain in loss
before price, M for censoring, c for price and m for a lower bound on
E[G] − c. A paid missing reply keeps the prior. Expected net gain becomes
E[G] − c − E[MG]. If P(M) ≤ r, then it is at least m − r K, where K bounds
the positive part of G (2 for summed binary Brier, 1 for unit decision loss
with zero price). If M is independent of G and P(M)=r, the stronger bound is
(1−r)m − rc. Neither assumption is established by recording a missing rate.
A missing week need not even have a well-defined latent answer. This
calculation explains a boundary of the original guarantee. It changes no
acquisition, endpoint or decision rule.
