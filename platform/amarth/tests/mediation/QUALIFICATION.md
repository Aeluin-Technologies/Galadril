# What a binary mediation study can establish

The [independent enumeration](falsification_test.py) checks one question.
Can randomized assignment and a complete binary table distinguish offsetting
interventional effects from a hidden common cause? **No.** Both mechanisms
below generate the same factual rows. A strong decision depends on an
exchangeability assumption that the table cannot verify.

## Identification boundary

For binary assignment X, mediator M and later outcome Y, write R(a,b) for
the mean under assignment a and an independent draw of M from arm b.
The profile fixes the order of the two policy changes. It measures the
direct change R(1,0)−R(0,0), followed by the indirect change
R(1,1)−R(1,0). Their sum is R(1,1)−R(0,0).

Random assignment with positive probability for both arms, stable
interventions, consistency, no interference and complete observation
identify the population treatment contrast. The decomposition additionally
requires mediator exchangeability within each treatment arm, appropriate
mediator support and no treatment-induced common cause of M and Y in this
unadjusted profile. These sufficient assumptions justify replacing R(a,a)
by the arm mean and averaging the treated conditional risks using control
mediator frequencies. The interval construction also assumes IID sampling.
It gives no protection against a wrong causal model. See
[Vansteelandt and Daniel](https://pmc.ncbi.nlm.nih.gov/articles/PMC5289540/)
on stochastic mediator interventions and [Miles](https://arxiv.org/abs/2203.00245)
on the distinction from individual mediation.

## Exhaustive counterexamples

The oracle uses rational arithmetic and evaluates structural assignments
directly. The provider receives only a design and an observation window.
For each policy, enumerate all 512 triples of independent disturbances
U, V, D, each uniform on 0 through 7. D determines the fresh mediator draw.
The outcome retains U and V. Observations instead enumerate both values of
randomized X and all 64 pairs U,V. There are no seeds or learned parameters.

Let M(x,u) equal one when u is below 1 for x=0 or below 7 for x=1.
In the first mechanism, Y equals one when V is below 5 if X=M, or below 1
otherwise. The hidden alternative always uses M(X,U) inside that comparison,
even when the actual mediator is replaced. Its response is invariant to
intervening on M. The 128 observed triples agree in order, and all four
assignment and mediator cells have positive mass.

| Mechanism | R(0,0) | R(1,0) | R(1,1) | R(0,1) | Direct | Indirect |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Interaction | 9/16 | 3/16 | 9/16 | 3/16 | −3/8 | +3/8 |
| Hidden shared cause | 9/16 | 9/16 | 9/16 | 9/16 | 0 | 0 |

Reversing the policy order in the first mechanism changes the indirect
contrast to −3/8. Reporting only a direction without its policy order is
ambiguous. Declaring the hidden cause or withholding exchangeability must
block the decomposition. If a caller wrongly declares exchangeability
and hides U, the emitted result is identical to the interaction case.
A matching replay cannot resolve the error.

For a separate support witness set M=1 only if X=0 and U<4. Both models
give outcome one when V<4 on the observed cells. One model always returns
zero at the unobserved (1,1) cell and the other always returns one.
The intermediate risks are 1/4 and 3/4 with identical observed rows and
the same null treatment contrast. Assigning a value to the missing cell
would silently determine the sign of both components. The current adapter
conservatively requires all four cells, even when a narrower contrast
would require fewer. Removing each cell separately tests this rule.

## Scope of qualification

The test exercises the existing private `decompose` and `verify` entries.
A 32-fold expansion of the 128-row exact table checks the offset decision
at fixed frequencies. A sparse variation retains one (1,0) record with
outcome zero and leaves the other cells unchanged. This challenges the
difference between empirical support and useful precision. The fixtures
deliberately exercise the IID declaration on deterministic tables. Repeated
rows with fresh IDs supply no new empirical evidence or coverage guarantee.

The separate [frozen development protocol](README.md) and [original
measurements](RESULTS.md) remain unchanged. The earlier 19/100 detections
near the equivalence margin remain a limitation. Enumeration is independent
of the estimator's formula, but it does not constitute a blinded external
study or an independent team replication. Nothing here qualifies natural
effects, individual mechanisms, transfer across populations, intervention
authority or production activation.

## Reproduction and decision criteria

The [test source](falsification_test.py) was signed in
`6cdf717660b09d2c8b0d0fc90a7a7be7bba8bc97` over
`fd0f3e96574972a91fff51369c6cc654377c85d8`. Its SHA-256 is
`23b2f98a9debe11fe4208503665cc6abefb53584b072a4227d425ed224e24e41`.
Use the following target on the BuildBuddy remote runner. Only its own
result on a tree containing that source can establish execution.

```sh
bazel test --config=ci --config=ci-test --lockfile_mode=error \
  --noremote_local_fallback --spawn_strategy=remote --nocache_test_results \
  //platform/amarth/tests/mediation:falsification_test
```

| Check | Required evidence |
| --- | --- |
| Supported interaction | Exact point contrasts (0, −3/8, +3/8), all inside the reported intervals, positive offset diagnostic |
| Hidden confounding | Equal factual laws, different policy risks and refusal on a declared hidden parent |
| Missing premise | Exchangeability omitted, no numerical result |
| Impossible mediator state | Equal factual laws with incompatible policies and refusal |
| Four one-cell deletions | Four refusals with no component estimates |
| One sparse cell | Both component intervals cross zero and the offset decision is inconclusive |
| Replay | Every issued study, including refusals, reproduces from its original inputs |

[BuildBuddy execution](https://app.buildbuddy.io/invocation/c25b2756-74c9-4748-b0d9-34e7763ad81f)
ran the signed test tree `51811efc8c437521135c5f318dc0c282801b4c59`
with test-result reuse disabled. The new falsification target passed
in 8.7 s, including every check in the table above. The existing
`mediation_test` passed in 7.6 s and `calibration` passed in 68.4 s.
These times measure complete test targets. They cannot establish
per-investigation service latency. The calibration replay used the old
samples. Its passing status checks computation and completeness only.
