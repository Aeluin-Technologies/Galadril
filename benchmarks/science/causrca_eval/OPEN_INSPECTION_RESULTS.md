# Open inspection evidence

This is an offline stress test on three exposed scenarios. The
[signed protocol](OPEN_INSPECTION.md) was fixed at
`607bf51b727397bba315eba472dc65d8fbdf3177` before evaluating this profile.
The implementation at `09eda57c590b19c0e8cf6b804e85664f5fcaf1bf` leaves
the [earlier negative controls](README.md) unchanged.

## Why an apparently unique explanation can fail

A single alarm with candidate parents A and B admits the two minimal sets
{A} and {B}. If both were actually manipulated, a faithful inspection of A
excludes {B}, leaving only {A}. That remaining set is incomplete. Keeping
{A,B} retains the joint truth. Even that expanded family can miss {A,H}
if H is an unobserved mechanism. The outside class that includes A remains
possible in both cases. A positive reading can justify further work on A
without excluding H.

The [finite controls](open_inspection_test.py) generate all 27 triples of
positive, negative or unavailable readings. An independent oracle enumerates
the possible failed source slot for each latent answer. An omitted or
refuted parent triggers a graph audit. Conflicting readings with a missing
third slot trigger a request for independent measurements. A candidate
whose sole member is positively supported can go to review, with the
specific task of looking for missing cofaults. The model never certifies
that such a candidate is exhaustive.

## Replay

On a BuildBuddy Linux runner with the pinned Bazel toolchains, use

```sh
bazel test --config=ci --config=ci-test --lockfile_mode=error \
  --spawn_strategy=remote --strategy=Genrule=remote \
  --strategy=TestRunner=remote --noremote_local_fallback \
  --nocache_test_results --test_output=all \
  //benchmarks/science/causrca_eval:open_inspection_test \
  //benchmarks/science/causrca_eval:open_replay \
  //benchmarks/science/causrca_eval:industry_replay
```

Retain the complete frozen table in `open_cases.jsonl`, the private paired
ledger in `open_grades.jsonl` and the aggregate `open_summary.json`. The
two policies receive identical panels. The two original perfect-answer
controls have a different budget and remain separate. The deterministic
response schedules need no random seed. No physical inspections took place.

## Observations

The [red test](https://app.buildbuddy.io/invocation/ef0f68ff-acf1-403c-b074-d7659c83afc2)
failed on the missing planner. [All three checks](https://app.buildbuddy.io/invocation/e7535291-0171-4349-bbc8-50e65f75ffa9)
then passed on tree `e84156b9c567d7350aedb27c9653b8dd59373b1b`.
The historical controls again retained 6 and 10 complete manipulated sets,
with 7 and 2 wrong singletons respectively, using five checks each.

The new matched policies used 39 attempted readings on 13 cases per
schedule. The unsupported case remained in every denominator. For each
supported case the blind action froze all 27 possible panels. Both methods
used the same panel for each of the 70 paired cases and schedules. The table
combines schedules only where the reported outcomes were identical. Values
are per schedule across 14 cases. A singleton means one named set, possibly
containing multiple channels. Omitted classes are counted separately.

| Schedule | Profile | Readings returned | Exact sets retained | Correct / wrong singletons | Empty / ambiguous | False sets | Omitted classes | Membership determinations / errors | Correct / wrong review leads |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Faithful or one error | Minimal | 39 | 6 | 6 / 7 | 1 / 0 | 7 | 0 | 13 / 0 | 0 / 4 |
| Faithful or one error | Open | 39 | 10 | 6 / 2 | 1 / 5 | 30 | 14 | 13 / 0 | 0 / 0 |
| Only wrong answer returned or two disagree | Minimal | 13 or 26 | 6 | 6 / 2 | 1 / 5 | 22 | 0 | 8 / 0 | 0 / 0 |
| Only wrong answer returned or two disagree | Open | 13 or 26 | 10 | 6 / 2 | 1 / 5 | 64 | 27 | 0 / 0 | 0 / 0 |
| Two errors | Minimal | 39 | 0 | 0 / 0 | 9 / 5 | 15 | 0 | 5 / 5 | 0 / 0 |
| Two errors | Open | 39 | 0 | 0 / 0 | 9 / 5 | 34 | 14 | 13 / 13 | 0 / 0 |

**The open model preserved useful alternatives at a cost.** With all three
readings and at most one error, the five wrong probe singletons became
ambiguous. The six correct singletons were pairs of channels. The two
remaining incorrect singletons were triples. One inspected member cannot
corroborate every member of either kind. Consequently the open model
proposed zero fully supported singleton reviews. It requested further
discrimination on 13 cases and a graph audit on one. Its 30 false named
alternatives compare with seven under minimality. The gains in set coverage
already appeared in the prior broader family. The open classes make missing
mechanisms explicit and allow abstention on partial findings when the
readings conflict.

**The 13 determined memberships were all positive.** Always answering yes
on supported cases would also score 13/13 on these labels. This replay
cannot establish specificity or field discrimination. In the incomplete
schedules the eight minimal determinations follow from the prior alone.
The open profile requested new measurements instead. With two simultaneous
errors it returned 13 wrong membership constraints. No automatic diagnosis
or operational activation is justified.

The following SHA-256 digests identify the retained private replay outputs.

| Artifact | SHA-256 |
| --- | --- |
| `open_cases.jsonl` | `8ebb757cfb57734d9243496c2098d37edebae423898f552e6fd7847c284e15e0` |
| `open_grades.jsonl` | `610f08ac3e22c36b27b4b917d698bf80dfe7cdf6ac4ee2ed80cec7f475ce0f5b` |
| `open_summary.json` | `caa14458993598d947961863675e938573b2896516b5e4b810d419f132a07548` |

## Post hoc attribution of membership determinations

For each of the 140 frozen grades, `membership_source` compares the original
membership answer with the answer obtained by withholding all three readings
while holding the question and rivals fixed. A panel alone supports an answer
when at least two readings agree under the assumed one-error bound. The
columns partition each schedule's 14 cases. The original outcomes and
denominators above remain unchanged.

| Schedule | Profile | Prior only | Prior and panel | Panel only | Undetermined |
| --- | --- | ---: | ---: | ---: | ---: |
| Faithful or one error | Minimal | 0 | 8 | 5 | 1 |
| Faithful or one error | Open | 0 | 0 | 13 | 1 |
| Only wrong answer returned or two disagree | Minimal | 8 | 0 | 0 | 6 |
| Only wrong answer returned or two disagree | Open | 0 | 0 | 0 | 14 |
| Two errors | Minimal | 0 | 0 | 5 | 9 |
| Two errors | Open | 0 | 0 | 13 | 1 |

In each incomplete schedule, reading-supported coverage was **0/14** for
both profiles. Conditional accuracy for that subset is undefined. Neither
profile issued a review lead. Counting the eight closed-model answers as
successful inspections would credit the panel for assumptions that survived
even complete nonresponse. With faithful readings or one error the panel
added only five minimal determinations and corroborated eight. Even correct
membership did not establish the entire mechanism, as the four wrong minimal
review leads show. When two readings failed, every surviving determination
was wrong in both profiles.
