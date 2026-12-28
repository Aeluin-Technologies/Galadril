# Split-register development results

[Fixed design](README.md) at 54052abe. [First BuildBuddy execution](https://app.buildbuddy.io/invocation/7c5beaf7-ee65-445d-a116-30ee71a72921)
at d3b0d4fb, with the original 100 environments per profile. No change of
threshold, estimator, random stream or denominator after observation.
These public development streams cannot become holdouts.

A applies a frozen matched score directly. AL uses the equality frequency
in 128 retained LI partitions per booking. Each arm uses Amarth for the
same working contrast. The arms are paired within profile only. Candidate
recall is one by construction. The experiment has no blocking comparison.

| Profile | Arm | Precision | Recall | False links | Ties | Estimated / 100 | Bias on answers | RMSE on answers | All-environment loss |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Stable | A | .9875 | .9238 | 14 | 0 | 100 | −.1029 | .4493 | .19137 |
| Stable | AL | .9832 | .9280 | 19 | 2 | 98 | −.1126 | .4463 | .20467 |
| Damaged | A | .9459 | .3496 | 23 | 0 | 99 | −.3837 | .7688 | .41522 |
| Damaged | AL | .9345 | .3843 | 31 | 10 | 89 | −.4031 | .7116 | .43482 |

Each profile has 2,400 bookings, including 1,195 and 1,150 true links,
respectively. The false-link denominators are 1,205 and 1,250. One damaged
environment has no overlap in either reconstruction. The direct DoWhy 0.14
estimate matches Amarth on all 386 accepted contrasts. The oracle-linked
losses are .19219 and .21118. Finite-sample oracle loss can exceed a
reconstructed loss. A match with DoWhy checks arithmetic under the working
model. It cannot certify the causal assumptions after record linkage.

## Paired decision

The loss reduction A minus AL is −.01330 (paired bootstrap 95% interval
[−.03931, .00602]) and −.01960 ([−.07201, .03134]). Neither profile
demonstrates improvement. These exploratory intervals are per profile.
Keep every refusal at its prespecified loss of one.

A post-run check found that all 70 disagreements share the same three
field comparisons (0, 0, 1) and the score .470493 rounded to six decimals.
Of A's negative decisions, AL converts 58 to links (45 true, 13 false)
and 12 to refusals. Decompose the paired reduction by answer status
using the original denominator of 100. Common answers contribute +.00289
and +.02725, while additional refusals contribute −.01619 and −.04686.
Lower RMSE among accepted estimates alone hides this selection.
This decomposition cannot support tuning the refusal policy.

At this population size and prior, exact conditional linkage agrees with
the score by construction. Finite sampling changes a hard decision without
adding evidence. Use the exact conditional for this two-state diagnostic.
Retain full partitions for sensitivity in actual dependent populations.
Do not infer calibration, the benefit of collective linkage, a marginal
causal effect, or the value of historical or ontological enrichment.

## Execution and replay

On the isolated worker, total profile time was 7.59 s and 6.01 s. The
LI/GOL subprocess and transfer phase, including batch scheduling and archive
writes, used 4.87 s and 3.62 s respectively with four concurrent workers.
Parent peak RSS was 316,808 KiB. Child CPU time was 31.11 s across both
profiles. Neither counter establishes total concurrent memory. First-use
costs, shared processes and the fixed order of the adapter before direct
DoWhy preclude a head-to-head provider speed claim.

Run the manual target `//benchmarks/science/registers:study` on BuildBuddy
with test caching disabled. Preserve model.json, both binary streams,
the inputs and trials JSONL files, results.jsonl and worker.json. Compare
model and exchange bytes, then every response, decision, estimate and loss
excluding clocks. First-run SHA-256 values follow.

| File | Digest |
| --- | --- |
| model.json | 1eb4ad3d76d6dd0cb293e5d40f35cde919681a9ba2ea4207497a3fa521460956 |
| stable.bin | 75440c0cd5339fcd78335e74633caae91dcac2add8f880d13baec8e71a8b42b8 |
| damaged.bin | bfb3bd3e46d7cdf964afe854896494025f720d9cce2e5b8f270b36dd982c2fe8 |

Rust verifies the pinned LI population inside a synthetic authorization
fixture. The trusted Python host hashes the returned bytes and checks order
and completeness. It holds private responses and verifies their pins before
estimation. This setup cannot qualify a hostile caller, production grants,
durable recovery, distributed revocation or a Vision publication.
