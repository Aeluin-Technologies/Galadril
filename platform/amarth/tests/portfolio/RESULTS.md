# A cheaper portfolio missed useful evidence

**Keep automatic acquisition disabled.** The exact pricing policy covered the
same rival pairs at lower cost. It found a useful challenge in 48 of 120
cases, six fewer than the greedy comparison. The [frozen study](PROTOCOL.md)
establishes optimization correctness on a finite family. It gives no evidence
of superior scientific performance.

## What the two policies bought

Each policy had 15 credits for each of the same 120 fresh cohorts. The
[paired records](tariffs.tsv) include each field price, seed and quote.
Quotes above 15 cost zero in actual spend and count as abstentions.
A hit means at least one correct rejection. A false alarm means at least
one false rejection. Both are binary per cohort.

| Quantity | Exact minimum | Union of pairwise minima |
|---|---:|---:|
| Total quoted credits | 1,368 | 1,464 |
| Total spent credits | 896 | 936 |
| Funded | 96 | 96 |
| Abstained | 24 | 24 |
| Useful challenge | 48 | 54 |
| No useful challenge including abstention | 72 | 66 |
| False alarm | 0 | 0 |

Exact selection saved 40 spent credits (4.27%) and lost five percentage
points of detection across the complete roster. It won two paired comparisons,
lost eight and tied 110. Every exact choice agreed with exhaustive enumeration.
Thirty quotes were cheaper and only sixteen of these were funded. The roster
exhausts the stated tariffs for one synthetic mechanism. These are descriptive
paired differences. A sampling distribution over real tariffs and mechanisms
was never specified. Zero observed false alarms cannot certify future safety.

### Why lower cost lost signal

The C–D disagreement requires X. The A–C disagreement additionally requires
C or Z. Covering A–D then requires M or Y. This gives a closed form for the
minimum. Buy X, the cheaper of C and Z, and the cheaper of M and Y. Under
mechanism D the only material challenges involve M. Replacing M with Y can
remove every such test while retaining a potential challenge to every
witnessed pair. The simultaneous power statement applies only to measured
material alternatives. It cannot ensure that the planner measures one.

For tariff 54, X, M, Y, C, Z cost 4, 2, 1, 8, 16. The exact panel XYC cost
13 and found no challenge. Greedy acquisition also included M, cost 15 and
detected a challenge. The opposite occurred for tariff 0. The policies
selected XMC and XYC for 11 and 13 credits respectively. No outcome was
available during selection. The exhausted A–B pair retained its request
for separate randomized evidence throughout.

## Method allocation and causal limits

All 7,560 decisions matched the independent enumeration of method sets,
values and costs. Of these, 1,234 yielded a unique option and 56 preserved
tied options without choosing. Refusals included 3,024 unsupported sample
counts, 2,016 unavailable required products and 1,230 budget failures.
These comparisons used no fits. They verify the registered allocation rule,
without measuring provider accuracy or observed compute cost.

The separate static challenge ran PC, GES and FCI on each of twelve shared
512-row samples under the hypothetical sufficiency declaration. Under
possible confounding the planner proposed only FCI. All three methods
retained the X,Y adjacency for every seed. The native endpoint pairs below
are ordered by X then Y. A tail is −1, an arrowhead 1 and a circle 2.

| Seeds | PC | GES | FCI |
|---|---|---|---|
| 9301, 9302 | (1, −1) | (−1, −1) | (1, 2) |
| 9300, 9303–9311 | (−1, −1) | (−1, −1) | (2, 2) |

A Gaussian model with Var(X) = 2 and Y = X/2 + ε, with independent Gaussian
ε of variance 1.5, gives the same law as the hidden common-cause generator.
Its unit intervention effect is 0.5. The common-cause model gives zero.
Unanimous adjacency cannot distinguish these effects. No vote, causal
promotion, automatic acquisition or learned policy was enabled.

## Reproduction and evidence

Run `//platform/amarth/tests/portfolio:qualification_test` with
`--test_output=all` on BuildBuddy. The [initial check](https://app.buildbuddy.io/invocation/ef0f68ff-acf1-403c-b074-d7659c83afc2)
failed at the missing benchmark import. The [qualification run](https://app.buildbuddy.io/invocation/7f325ae1-2d67-4013-80c0-9e2e86307637)
passed all three checks on the combined tree below. The package uses synthetic
authorization inputs. It cannot verify live authority, service persistence,
transportability or fleet resource limits. The benchmark author also worked
on the planner. Independent review remains necessary.

| Evidence | Immutable reference |
|---|---|
| Registered protocol commit | `c6dfa4ca9b3dfd28a3e93e37a7cd405503611ee7` |
| Benchmark commit | `2cce7cd5f88d6b006abb0d6f8e15837d37dab63a` |
| Base for remote patch | `516a95ade48c9ce3acb9ce824c6552a1f478a0b8` |
| Remote source tree | `8d69553fdfafa479641512683873f7a523a3be86` |
| Protocol SHA-256 | `fce3ba06aaed3edaa74bcde13950f7adcec851e131846d647d3bd6d8613dfcba` |
| Test log SHA-256 | `cbf6147b7d96c49ee370449ff180d92b0d8867a4958108ef14f81b797e3afe12` |
| Paired records SHA-256 | `cf066791af953ac752eabc244f55b1044f199905896317a521ff379b409c1324` |
