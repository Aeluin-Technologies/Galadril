# A conditional finding from the Rothamsted field trial

Under the [frozen protocol](PAIRED_TRIAL.md), assigning the recorded 0.6
instead of 0 cwt/acre treatment increased estimated mean grain weight by
**11.00 lb per 1/80-acre subplot**. This concerns the 36 selected subplots
of the 1931 experiment, conditional on variety and intermediate assignments.
It does not establish a dose response, an optimum or an individual effect.

## Evidence

All 72 physical locations occur exactly once. Within each of the 18 two-by-two
whole plots, the four doses occur once each under a single block and variety.
DoWhy returned the categorical pair as its adjustment set. The estimated
coefficient agreed with the 18-pair mean to within 1e-9 lb. All 18 observed
differences were positive. These two calculations reuse the same data and
count as one piece of evidence.

Under independent uniform assignment within whole plots and no interference,
only two of 262,144 possible paired assignments are at least as extreme.
The two-sided randomization p-value is 0.00000762939453125. This rejects the
sharp null of no effect anywhere. It does not test a weak null of zero average
effect exactly. The 95% sensitivity interval of **8.19 to 13.81 lb** assumes
six independent, identically distributed Gaussian block means. With six
blocks that assumption is difficult to assess.

| Block | Mean difference (lb) | Mean with this block omitted (lb) |
|---|---:|---:|
| B1 | 11.333 | 10.933 |
| B2 | 7.417 | 11.717 |
| B3 | 8.250 | 11.550 |
| B4 | 11.500 | 10.900 |
| B5 | 13.667 | 10.467 |
| B6 | 13.833 | 10.433 |

## What could overturn this conclusion?

The [experimental account](https://search.r-project.org/CRAN/refmans/dae/html/Oats.dat.html)
describes randomized allocation. The physical checks cannot verify uniform,
independent permutations. An allocation ledger showing constrained swaps
would require a new reference distribution. Evidence of fertilizer movement
between subplots would challenge the treatment definition. Obtain the ledger,
or repeat with buffer strips and independently recorded assignments before
extrapolating. The historical comparison cannot isolate those alternatives.

## Reproduction and limits

Use the remote BuildBuddy target `//platform/amarth/tests:test_paired`.
The [adapter](src/amarth/trials/paired.py) accepts the
[attributed source](tests/fixtures/yates.oats.LICENSE) at one exact digest.
[Tests](tests/test_paired.py) cover known effects, a sharp null, a reversal
on omission, mismatched versions, incorrect identification, malformed
layouts and modified evidence. The [archive](tests/fixtures/yates.replay.json)
comes from the [first complete output with ordered labels](https://app.buildbuddy.io/invocation/ca63c33c-4807-4dd7-9fc9-241b9cb02294).
It contains the graph, assumptions, population, ordered pairs, versions,
provider outputs, uncertainty and challenges. The verifier recomputes from
the source and checks the exact serialized output on the pinned stack.
Floating-point or format drift requires review. The stored conclusion never
serves as an input to estimation.

Source currency is separate from scientific support. A revised file makes
this evidence obsolete for that revision while preserving the original
result. The receipt test below concerns contract and lineage checks only.
Cross-service authentication, identity inference and Vision publication
remain outside this study.

## What survives a read?

Run `//platform/amarth/tests:test_transfer` on BuildBuddy alongside
`//platform/amarth/tests:test_paired` and
`//platform/knowledge/receipts:study_receipts_test`. The Python
[producer](src/amarth/trials/transfer.py) requires a fresh exact replay.
It preserves the original archive as UTF-8 and presents the source and
protocol digests with 18 allocations in report order. Each allocation
contains four physical row and column pairs, in increasing dose order.

The test-only [Rust reader](tests/receipts/peer.rs) trusts the pinned
public fixtures independently of the submitted document. It
[indexes the original TSV](tests/receipts/layout.rs) by whole plot and
dose, checks all 18 differences and builds the expected sequence of
36 addresses in DoWhy input order, control then treated. The reported
difference is treated minus control. Intermediate allocations remain in
the 72-entry roster because the estimand conditions on those assignments.
An occurrence is SHA-256 of the 32-byte source digest followed by the
one-byte physical row and one-byte column, both one-based.

GOL checks three distinct immutable [receipts](../knowledge/receipts/README.md)
over the same experiment. `Mechanism` refers to the assumed design graph,
`Identification` to the adjustment under the recorded assumptions and
`Estimate` to the conditional contrast. All three share the same 72 roots.
The controlled authority checks these roots, one slot obligation and the
request at both read and release. A failure in any slot withholds the
entire acknowledgment. This establishes agreement with a public reference.
The reader cannot authenticate a live issuer or distinguish a replayed
matching submission from a freshly generated one. This reader emits a
test acknowledgment only.

## What survives a correction?

The [private publication test](../eskg/postgres/tests/science.rs) starts
the actual [Amarth producer](tests/replay_trial.py) on the same worker.
It sends the original presentation and a second synthetic result to the
GOL reader before recording either in an isolated ESKG journal.

The second input changes grain from 20 to 21 lb at row 16, column 3 and
the corresponding fourfold yield from 80 to 84. This is a simulated change
to one control subplot. The original source and archive remain pinned.
The first pair loses one pound of difference, so the new estimate must be
11 − 1/18 lb. The other 17 differences and the conditional randomization
p-value remain unchanged. The alternate result always carries synthetic
origin. There is no evidence for a transcription error in the original.

The [ESKG adapter](../eskg/science/README.md) binds all three result roles,
including intermediate allocations and their guards, into one activation.
The test checks denial at commit, reconnects and checks both versions.
An authenticated production issuer and cross-service fencing remain open.
