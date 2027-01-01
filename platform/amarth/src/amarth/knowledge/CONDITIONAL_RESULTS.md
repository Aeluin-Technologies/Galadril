# When an extra observation helps and when to stop

[Qualification contract](CONDITIONAL.md) at d3e4feac. No default change,
production wheel, RPC, plugin or service activation. This proves a property
of a specified decision problem and checks the implementation on finite
examples. It adds no estimate of real-world instrument accuracy. The
[rivers](../../../../../benchmarks/science/causal_memory/PATH_RESULTS.md)
and [industrial](../../../../../benchmarks/science/causrca_eval/ACTIVE_RESULTS.md)
comparisons still concern the original nominal policy. No old case was
rescored, no reserve was opened and no eight-arm gain is claimed.

## Application boundary

Pass an explicit `Diagnostic` to `investigate` only when the host can bind
the loss contract to the exact baseline digest and scope. The omission
class and the contamination fraction are commitments made before readings.
Neither is fitted by Amarth. Each participating provider returns a `Menu`
under current read and release authority. It can supply a `Calibration`
for the complete menu in world order. Withhold an inapplicable instrument.
A missing calibration contributes no candidates to this profile. A stale
or contradictory contract fails the investigation. The original nominal
path is unchanged for the original uncalibrated menus.

Every attached calibration, including one from a losing menu, becomes a
trace dependency in either mode. A provider must authenticate the complete
bundle including the scope, baseline reference, world order, rate and
cost vectors, provenance and applicability. Its evidence describes the
independent source of calibration. The baseline reference binds a use of
the source, not a derivation from baseline outcomes. The host must attest
the link between the two. The kernel checks the references and declared
ancestry and refuses overlap with earlier evidence. Digests alone cannot
authenticate content or guarantee independent errors. Do not copy a
posterior or its calibration across snapshots, tenants or revisions.

`Trace.initial` is the unaided forecast. Each item in `checks` records the
state before an acquisition or the final stop. Only feasible calibrated
offers with positive nominal Brier value need bounds because the nominal
model belongs to the uncertainty set. `review.net` is the chosen nominal
value, not its guarantee. The two floors are stored separately. An empty
set of acceptable questions preserves the prediction and spent budget.
If the lower probability of the transcript becomes zero, `supported` is
false. Buy nothing further. Retain the nominal forecast and its implied
decision as the terminal quantities for scoring. Substituting a new
abstention, withdrawing the forecast or ignoring charges would change the
loss and invalidate the telescoping argument. No trace authorizes release.

## Exact counterexamples

These examples use the declared instrument laws of the contract tests.
The names ESKG and Vision identify controlled test doubles. Their likelihoods
are not estimates for those services.

**A positive Brier guarantee can coexist with a worse diagnosis.** For
prior (1/4, 3/4), nominal yes rates (9/20, 17/20) and intervals
[9/20, 11/20] and [49/60, 17/20], the worst Brier gain after the 1/100 fee
is +1/100. The worst diagnostic gain is −1/40. The nominal policy buys,
the decision profile conserves the original diagnosis and pays nothing.

**A second reading can correct or spoil the first decision.** With equal
prior weights, the first yes rates are (1/20, 18/25), the second are
(1/5, 4/5). Prices are 1/100 and 1/50. At each of the three contamination
levels below the first instrument wins. A yes gives probability 72/77
for class one. No second reply can change the verdict. A no gives 28/123.
A subsequent yes would raise it to 112/207, a no would lower it to 7/102.
The lowest compatible probability after the first no is

    q = 28(1−e)/(123+67e).

Only a subsequent yes switches the verdict. Its worst expected diagnostic
benefit is q − 1/5. The second question needs a strictly positive margin.

| Initial contamination | Decision floor after no | Priced Brier floor after no | Follow up | Total fee on this branch |
|---|---:|---:|---|---:|
| 1/25 | 109/7855 | .072380 | yes | .03 |
| 17/207 | 0 | .065024 | no | .01 |
| 1/10 | −37/6485 | .062000 | no | .01 |

The threshold 17/207 is specific to these inputs. It is not a configured
cutoff. Changing only the upper yes rate of the first instrument in world
one to 17/20 with e=0 also turns the second decision floor negative
(−7/110). The first no now carries less information in some allowed
models. Restarting from the nominal posterior would incorrectly buy again.

**What caution costs.** As an algebraic check, integrate the terminal
decisions over both worlds. With true initial class-one mass p, buying the
second bit after no instead of always stopping after the first decreases
unconditional diagnostic loss by (207p−95)/500. With e=1/25 that reduction
is between .00872 and .02528. At e=1/10, stopping avoids an increase of
.00370 at p=.45 but forgoes a possible reduction of .03770 at p=.55. At
the nominal p=.5 the loss would decrease from .165 to .148 for an average
additional charge of .01230 in Brier units. These are exact consequences
of the fixture. They cannot establish a preference between the two
policies in an unknown population.

## Verification

- [Missing behavior](https://app.buildbuddy.io/invocation/6dc46e09-84d9-4563-9759-bbe82ff873a2)
  was established before implementing either module. A separate reviewer
  supplied the vertex oracle before reading the optimizer. Its 648 checks
  cover every product of six intervals in three worlds at three
  contamination levels. It evaluates every likelihood corner and every
  point-mass contaminant, including possible null histories.
- A [failing bound check](https://app.buildbuddy.io/invocation/5e18d5e0-1c75-4a66-98d2-1e833abd90f7)
  exposed traversal of calibration data before the combined offer limit.
  Validate the aggregate before inspecting the rates. Provider calls and
  payload sizes still need independent limits at the host.
- [Terminal branches and oracle](https://app.buildbuddy.io/invocation/6a199750-30ae-4e31-9708-a0f35409e9e7)
  include the exact zero threshold, a contaminated posterior, uncertainty
  in an earlier answer and a possible null history. Reproduce with the
  BuildBuddy targets `//platform/amarth/src/amarth/knowledge:conditional_test`
  and `//platform/amarth/src/amarth/knowledge:investigation_test`, plus
  the sensitivity and acquisition tests in the same package.
- The [first quality pass](https://app.buildbuddy.io/invocation/ebd7d3f1-8057-4831-af80-17d00be141b1)
  reported an implicit Any in the tiny-denominator example. The signed
  implementation at `efe1350bff7ab2217de5a38381bb9237db5ba9a7`
  uses the equivalent exact rational string and no diagnostic suppression.
  The manual derivation and the counterexamples are independent checks
  of a finite model. They do not constitute a machine-verified proof.
