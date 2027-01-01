# A single held-out historical measurement experiment

Prospective addendum to #312. Keep all earlier cuts, losses and adverse
outcomes unchanged. No production hook. Lock this design, implementation,
independent formula reader and scoring before inspecting training measurements.
Lock the fitted table before East. No second choice of period, signal,
population, stratum, threshold, acquisition price or endpoint after opening.

## What can be learned

Can Amarth improve a decision about direction on a *given adjacent pair*
by conditionally requesting the discharge order from an older week?
Use the released topology as reference. Two-way and absent links are outside
the estimand. Neither a mechanism, a skeleton, an effect, nor the absence of
latent confounding follows from recovering this label. Geographic and temporal
shift occur together. Prior pilots inspected topology and station metadata.
This is a held-out decision protocol, not an untouched dataset. Even the
reference could reflect some of the physical knowledge used by the comparator.

Source is the [first release](https://github.com/CausalRivers/causalrivers/releases/tag/First_release)
of CausalRivers, product.zip SHA256
`4f779fa9222653af092046eacba39a955cc65638bfb70fb7e31a32d9d8373b55`.
See [license and exposure](../rivers/README.md). Never publish station rows.

## Fixed cut and observations

* Bavaria trains. East evaluates. Use weak components on the full directed
  release before removing loops or reciprocals. Reject ambiguous station
  metadata. Exclude entire East components touching confounder_3 group 0,
  random_3 groups 0 or 68, 59, 176, 257, or a Bavaria or flood station matched
  by exact (provider, original ID) or exact finite coordinate pair. Unmatched
  aliases and wider watershed dependence may remain. Keep an empty cut empty.
* Greedily take nonreciprocal nonloop edges without station reuse in order of
  SHA256 of ASCII `transfer-v1:minID,maxID` with numerical tie break. Order the
  resulting aliases by SHA256 of `transfer-alias-v1:ID`, then ID. Number retained
  components from zero by smallest original node. Only anonymous values and an
  alignment index reach the feature functions. Predict 1 for alias 0 to 1.
* Older window Q2 2019, current Q1 2020 in Bavaria. Older Q2 2021, current Q1
  2022 in East. For each retain the last complete simultaneous run suffix of
  672 native quarter hours within the half-open quarter. Preserve source clock
  and units. No filling, concatenating across gaps or normalizing.
* Current direction by smaller total to larger (math.fsum), the pair heuristic
  motivated by [Stein et al., §3.3](https://arxiv.org/pdf/2503.17452) without
  graph postprocessing. Also run the existing Amarth Tigramite PCMCI on the
  raw pair, lags 1–3, PC alpha .2, BH q at most .05 and absolute statistic
  at least .05, conditioning dimension up to 5. Neither or both directions
  yield an open proposal. Preserve unavailable windows, ties and provider
  failures separately. A current tie or missing window or provider failure
  gives a neutral calibrated forecast and no purchase. Always report raw
  current-order and unique-PCMCI controls and the old-only control, abstaining
  when their own direction is unavailable.
* One historical bit, the older smaller-to-larger order. Compare positive
  observation delivery via a scoped Rust ESKG peer and a flat table byte for
  byte. Fail closed on refusal, mismatch or transport error. Both are the
  same evidence. Neither an identity matcher nor an independent second vote.
  All arms face the same menu, price .01 summed Brier units per attempt,
  cap one. Charge attempts even if a tie or missing week returns no bit,
  retaining the precommitted prior. Offline replay materializes all answers
  for controls. Keep acquisition count separate from measured replay costs.

## Forecasts and uncertainty

Assign whole Bavaria components in decreasing roster size, then component
number, to the smaller group by total pairs, prior first on ties. Fit on
complete pairs only after assignment. In the lag view propose the unique
PCMCI direction, otherwise 1, in strata unique or open. In the flow view
propose the current order in strata same, opposite, open relative to PCMCI.
This conditions on the available order for the primary comparison. It does
not assume repeated discharge ranks are independent given direction.

Let Y denote proposal correctness and A agreement of the older order with
the proposal. Learn p = P(Y) on prior components and q0, q1 = P(A | Y=0,1)
on the other components, separately in each stratum. Use (2s+1)/(2n+2)
with s successes among n pairs. Use extrema of full and delete-one-component
estimates, [0,1] for empty full cells. Enclose the prior range [l,u] by
epsilon = max((p-l)/p,(u-p)/(1-p)) contamination. These are sensitivity
assumptions, neither confidence intervals nor transport guarantees.

Evaluate four policies in each view with the same posterior table. Prior
never buys, always requests every usable pair, nominal requires positive
expected net Brier gain and guard also requires strictly positive worst-case
net Brier and decision gains under the frozen envelope. Use Amarth's exact
binary update, frozen decisions at posterior above/below 1/2, abstain on
equality. Verify independently with all eight parameter corners per stratum.
Seal East current proposals, policies and both possible updates before East
history. Seal terminal predictions before separate East label release.

## Acceptance and reporting

Primary contrast is flow prior minus flow guard mean decision loss over the
entire East roster, equal pair weights. Correct costs zero, wrong one,
abstention 1/2. Missing initial information gets P(direction 1)=1/2.
Require at least .01 absolute improvement, strictly positive lower endpoint
of a paired 95% component resampling interval and no increase in mean summed
binary Brier plus attempts times .01. Sample whole weak components with
replacement, same count, 10,000 draws via Python Random(20270101). Use
sorted ranks 250 and 9750 (one-based). Report delete-one-component range.
Treat as descriptive if fewer than 20 components, fewer than 10 informative
components, or independence is untenable. No substitutions for this contrast.
Zero purchases cannot establish a benefit.

Report all other contrasts descriptively, including guard vs nominal
(rejected purchases), guard vs always, both views, hard controls, complete
pairs, direction balance, corrections, regressions, abstention transitions,
coverage, errors, calibration (ten equal bins on direction probability,
upper bin at boundaries, 1 included), raw and priced Brier and per-stage
times. No probability scores on hard controls. Preserve failures and negative
outcomes. Neither agreement between carriers nor benefits of additional
information demonstrate a superior graph algorithm, policy activation,
or broader four-engine qualification.
