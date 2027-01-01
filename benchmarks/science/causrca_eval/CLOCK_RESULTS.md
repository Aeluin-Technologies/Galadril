# A hydraulic cause was observed and then lost in the last state

**One complete diagnosis recovered with graph advice. Keep the policy
off.** The [previous audit](OPPORTUNITY_RESULTS.md) found one hydraulic
run missing a manipulated channel from the entire autonomous list. This
[locked follow-up](CLOCK.md) locates the omission. The channel had a
publication strictly before the last alarm and another **strictly after**
it. The original last-state projection excluded the channel altogether.
There was no tie and the prefix already contained the signal.

The effect is measurable on one previously exposed hardware-in-the-loop
run. The intervention changes the representation of existing data and
the diagnostic ranking. It does not show that an observed signal caused
an alarm or that repairing the channel would fix the machine.

## Inputs and comparison

TimeRank first reduces the event log to its last record per channel.
Its autonomous rule admits a non-alarm channel if it precedes any final
alarm record, including resets. If L is the latest alarm publication,
this is equivalent to last < L. Removing only non-alarm publications
at or after L makes the rule first < L. This adds exactly channels with
first < L ≤ last. Without alarms there is no such exclusion. The code
requests a changed view only when the two supports differ. Each view is
bounded by the same original diagnosis time. The timestamp passed to
the second worker can move back to L. The [official worker](official.sh)
and its ordering rules are unchanged.

- **A** is the original unfiltered TimeRank response.
- **W** is the original provider on the second view. It changed the
  relative order of old candidates in every run.
- **S** is Amarth's stable insertion. Keep the recovered slots of W and
  fill the remaining positions from A in order. This uniquely preserves
  every previous pairwise comparison while keeping the new slots.
- **T** appends the same recovered channels in W order after A. It
  cannot hurt AP@3 before graph advice, since each former hit keeps its
  position. This guarantee does not apply after graph promotion.
- **G** is the previous stable promotion of already ranked direct parents
  of active alarms. It is applied separately to each ranking using the
  original alarm state and the same reviewed graph. Flat and Rust journal
  deliveries agree. **P** is the original official expert comparator.

The two autonomous responses were materialized for every incident at
equal information and computation allowance. G arms receive a single
graph-informed ranking per incident, with all 14 cases included. The
previous seven-call allocation experiment is separate. P is a historical
full-coverage reference. It does not receive a new clock policy.

## Primary results

On test, **G(S) − G(A) = 1/28**, from 0.619048 to 0.654762 MAP@3.
S − A is zero. This yields a positive interaction of 1/28. All of it
comes from hydraulics. Complete recovery in three positions rises from
7/14 to 8/14. Correct first leads stay at 9/14. The probe still has no
correct first lead. No AP or first-lead regression occurs for G(S)
relative to G(A) in either panel.

The affected incident is identifiable from aggregates. In test hydraulics
only two original lists contained the complete set and both already
recovered it within three. All three do so after S and G. The prior
permutation ceiling and G(A) both averaged 5/6. Equality to the individual
upper bounds in aggregate implies equality on each run. Both fully
supported runs had AP 1, so the incomplete one had AP 1/2. All three
reach 1 under G(S). The weighted improvement is (1 − 1/2) / 14.

Appending alone with G gives 0.642857, an improvement of 1/42. The
remaining advantage of stable placement over appending is 1/84. Both
recover the same extra complete set. G(W) ties G(S) on test. This panel
cannot establish that preserving the old order is necessary for the gain.

On validation, **G(S) − G(A) = 0**. S alone loses 5/168 in MAP and two
correct first leads. The interaction of +5/168 reflects avoidance of that
loss. It cannot be counted as a validation gain over G(A). G(W) loses
one complete set and 1/42 in MAP. No variant was selected afterwards.

## Candidate burden

Count channel occurrences across incidents. Tied and Later require a
strict predecessor. No prior counts observed non-alarm channels without
one. Alarm counts published alarms and Unseen has no publication.
Missing equals the sum of those five mutually exclusive causes of
omission. Triggered and Old order changed count incidents.

| Split | System | n | Triggered | Old order changed | Missing | Tied | Later | No prior | Alarm | Unseen | Non-target additions |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| validation | all | 14 | 14 | 14 | 0 | 0 | 0 | 0 | 0 | 0 | 60 |
| validation | coolant | 6 | 6 | 6 | 0 | 0 | 0 | 0 | 0 | 0 | 29 |
| validation | hydraulics | 5 | 5 | 5 | 0 | 0 | 0 | 0 | 0 | 0 | 17 |
| validation | probe | 3 | 3 | 3 | 0 | 0 | 0 | 0 | 0 | 0 | 14 |
| test | all | 14 | 14 | 14 | 1 | 0 | 1 | 0 | 0 | 0 | 80 |
| test | coolant | 6 | 6 | 6 | 0 | 0 | 0 | 0 | 0 | 0 | 48 |
| test | hydraulics | 3 | 3 | 3 | 1 | 0 | 1 | 0 | 0 | 0 | 10 |
| test | probe | 5 | 5 | 5 | 0 | 0 | 0 | 0 | 0 | 0 | 22 |

The rule triggered on **28/28** runs. It added 60 candidates in validation,
none manipulated, and 81 in test, only one manipulated. That is one
target occurrence in 141 additions. No second call was saved. The
selection criterion detects a genuine representational gap, but does
not discriminate useful gaps well enough to justify activation.

## Paired MAP@3

Interaction is [G(S) − G(A)] − [S − A]. Values in each split are
incident-weighted. Each system has one scenario per evaluation split.

| Split | System | A | W | S | T | G(A) | G(W) | G(S) | G(T) | P | Interaction |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| validation | all | 0.309524 | 0.250000 | 0.279762 | 0.309524 | 0.809524 | 0.785714 | 0.809524 | 0.809524 | 0.809524 | 0.029762 |
| validation | coolant | 0.305556 | 0.250000 | 0.277778 | 0.305556 | 1.000000 | 0.944444 | 1.000000 | 1.000000 | 1.000000 | 0.027778 |
| validation | hydraulics | 0.500000 | 0.400000 | 0.450000 | 0.500000 | 1.000000 | 1.000000 | 1.000000 | 1.000000 | 1.000000 | 0.050000 |
| validation | probe | 0.000000 | 0.000000 | 0.000000 | 0.000000 | 0.111111 | 0.111111 | 0.111111 | 0.111111 | 0.111111 | 0.000000 |
| test | all | 0.178571 | 0.178571 | 0.178571 | 0.178571 | 0.619048 | 0.654762 | 0.654762 | 0.642857 | 0.625000 | 0.035714 |
| test | coolant | 0.333333 | 0.333333 | 0.333333 | 0.333333 | 0.916667 | 0.916667 | 0.916667 | 0.916667 | 0.972222 | 0.000000 |
| test | hydraulics | 0.166667 | 0.166667 | 0.166667 | 0.166667 | 0.833333 | 1.000000 | 1.000000 | 0.944444 | 0.750000 | 0.166667 |
| test | probe | 0.000000 | 0.000000 | 0.000000 | 0.000000 | 0.133333 | 0.133333 | 0.133333 | 0.133333 | 0.133333 | 0.000000 |

## Corrections, regressions and coverage

Entries sums list lengths. Complete lists counts incidents with every
manipulated channel anywhere in the ranking. Top one counts a manipulated
first entry, All three requires the complete set in the first three slots.
Withdrawn counts empty lists. Plus and minus count paired improvements
and regressions in first lead, complete sets within three and AP@3.
G(W), G(S) and G(T) are compared to G(A). All other rows are compared
to A. First-lead changes require two named answers.

| Split | Arm | Entries | Complete lists | Top one | All three | Withdrawn | First +/− | Set +/− | AP +/− |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| validation | A | 648 | 14 | 8 | 0 | 0 | 0/0 | 0/0 | 0/0 |
| validation | W | 708 | 14 | 6 | 0 | 0 | 0/2 | 0/0 | 0/2 |
| validation | S | 708 | 14 | 6 | 0 | 0 | 0/2 | 0/0 | 0/2 |
| validation | T | 708 | 14 | 8 | 0 | 0 | 0/0 | 0/0 | 0/0 |
| validation | G(A) | 648 | 14 | 11 | 11 | 0 | 3/0 | 11/0 | 13/0 |
| validation | G(W) | 708 | 14 | 11 | 10 | 0 | 0/0 | 0/1 | 0/1 |
| validation | G(S) | 708 | 14 | 11 | 11 | 0 | 0/0 | 0/0 | 0/0 |
| validation | G(T) | 708 | 14 | 11 | 11 | 0 | 0/0 | 0/0 | 0/0 |
| validation | P | 648 | 14 | 11 | 11 | 0 | 3/0 | 11/0 | 13/0 |
| test | A | 610 | 13 | 3 | 1 | 0 | 0/0 | 0/0 | 0/0 |
| test | W | 691 | 14 | 3 | 1 | 0 | 0/0 | 0/0 | 0/0 |
| test | S | 691 | 14 | 3 | 1 | 0 | 0/0 | 0/0 | 0/0 |
| test | T | 691 | 14 | 3 | 1 | 0 | 0/0 | 0/0 | 0/0 |
| test | G(A) | 610 | 13 | 9 | 7 | 0 | 6/0 | 6/0 | 12/0 |
| test | G(W) | 691 | 14 | 9 | 8 | 0 | 0/0 | 1/0 | 1/0 |
| test | G(S) | 691 | 14 | 9 | 8 | 0 | 0/0 | 1/0 | 1/0 |
| test | G(T) | 691 | 14 | 9 | 8 | 0 | 0/0 | 1/0 | 1/0 |
| test | P | 610 | 13 | 8 | 8 | 0 | 5/0 | 7/0 | 13/0 |

These are deterministic ranks. There is no probability output to calibrate.
No new independent scenarios or stochastic inspection readings were
introduced. The existing negative calibration, selection and unique-cause
results remain in force. The observed four-arm interaction isolates
temporal representation and graph advice. It cannot attribute a gain
to the ESKG carrier, GOL, identity inference or a live authority.

## Reproduction and boundaries

[Protocol](https://github.com/Aeluin-Technologies/Galadril/blob/afe3bda0e27f1dc5f75ce84964d84195f6ae394d/benchmarks/science/causrca_eval/CLOCK.md)
and [implementation](https://github.com/Aeluin-Technologies/Galadril/commit/50162dce3e97c88e3b6251e4a8bde56dc49a4ebd)
on tree `75665fb7390974b8487ea9ddad571d0afd6e60f6`.
The [blind stage](https://app.buildbuddy.io/invocation/c5c1db22-a5a0-4bc7-8758-9c74efedc71a)
runs before the [paired grading](https://app.buildbuddy.io/invocation/5dc0893b-c8b0-491d-9663-d89c45a24707).
The blind actions see anonymous evaluation prefixes, official autonomous
answers and the projected views only. Separate networkless actions run
the same official worker on those views. The [independent check](clock_oracle.py)
uses floating-point CSV clocks alongside the integer millisecond contract
and verifies the exact rows, complete supports, inserted slots and orders.

The private grader reconstructs the entire paired commitment before
reproducing the earlier score file and its [input bindings](TRIAGE_RESULTS.md).
It then verifies the correspondence of case digests, original rankings
and graph transfers. The custodian can see the archive. The commitment
protects against mismatched inputs within this build and is no substitute
for a trusted provider or a distributed authorization. Invalidate both
views on a changed input, scope or revocation. None of these test-only
operations is registered for production.

Run on the private BuildBuddy remote runner at the above implementation
revision with the [existing locked archive](../causrca/lock.json). The
6 GB reservation is a scheduler request. Only aggregate JSON may leave
the private grading action. No seed is required.

```sh
bazel test --config=ci --config=ci-test --lockfile_mode=error \
  --spawn_strategy=remote --strategy=Genrule=remote \
  --strategy=TestRunner=remote --noremote_local_fallback \
  --nocache_test_results --runs_per_test=1 --flaky_test_attempts=1 \
  //benchmarks/science/causrca_eval:clock_replay
```

| Evidence | SHA-256 |
| --- | --- |
| Paired view commitment | `8dad09031aad75cfcb0ffc88ee0d992d5fb1a4ad607a76f292b20e557e7d5ee5` |
| Historical score bytes | `dc4d54dcbe7e6f57dcb9b64896aee76b039147ec99ba686f7a453e98a197d689` |
| Released clock.json | `9c97977002fba45f7d8f602d7fce207d6fabe3d6eff0ba3b2959ca101197d888` |
