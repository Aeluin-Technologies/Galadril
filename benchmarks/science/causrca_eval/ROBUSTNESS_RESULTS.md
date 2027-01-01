# Can a paid inspection change a diagnosis?

**No strictly positive lower bound on diagnostic benefit in 13 purchases.**
Five retain a positive lower bound on expected Brier improvement after
cost, at the registered prior. None retains both benefits. The remaining
eight have neither guarantee. One family has no question, no gain and no
cost. These are counts of frozen plans, with no sampling interpretation.
Keep automatic diagnosis and the acquisition policy off.

## Why the distinction matters

The proposed action was already known, as were the [adverse replay
results](ACTIVE_RESULTS.md). This [separately frozen calculation](ROBUSTNESS.md)
varies the response law without changing any prediction, tie or decision.
It never uses an outcome to determine a bound. It compares asking with
stopping. It does not rank alternative channels or establish a gain over
uniform inspection.

- Eight plans have one named set and an omitted class, OTHER. The prior
  splits evenly. The nominal positive response probabilities are 4/5 and
  1/2. If the omitted set also contains the channel, both probabilities
  can be 4/5. The answer then conveys no class information. The frozen
  posterior still moves from 1/2 to 8/13 on yes and 2/7 on no. It pays
  for the reading and can be worse than the initial probability. The
  verdict changes from abstention to the named set only on yes. When both
  classes respond identically that change breaks even on diagnostic loss.
- Five plans split ten or fourteen named sets. The answer can move mass
  across groups but neither response brings any named set above 1/2.
  Every branch still abstains. A better probability score cannot justify
  a claim of improved diagnosis here.
- These two situations are identifiable from the plan alone. Neither
  detects whether a particular true set is missing. In particular this
  audit cannot repair the three nonempty omissions found during the
  earlier replay. Never drop any of these families from that comparison.

## Sharp sensitivity bounds

Positive gain means lower expected loss. Let n count named sets and k
count those containing the selected channel. Hold the uniform prior over
n + 1 classes fixed. Only the yes rate of OTHER ranges over [1/5, 4/5].
The interval follows from the simulated membership law. It is not a
confidence interval. Minima for the two losses are marginal bounds.
The worst world also permits all prior weight on one class. The last
column gives the first contamination fraction at which the lower bound
is nonpositive, including equality.

| n | k | Plans | Priced Brier gain | Minimum | Maximum | Worst world | First crossing |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 1 | 1 | 8 | .039451 | −.049669 | .128570 | −.148570 | 0 |
| 10 | 4 | 1 | .019015 | .018270 | .019761 | −.045725 | 179549269/628909200 |
| 14 | 7 | 4 | .012400 | .012400 | .012400 | −.032400 | 31/112 |

| n | k | Plans | Diagnostic gain | Minimum | Maximum | Worst world | First crossing |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 1 | 1 | 8 | .075 | 0 | .15 | −.4 | 0 |
| 10 | 4 | 1 | 0 | 0 | 0 | 0 | 0 |
| 14 | 7 | 4 | 0 | 0 | 0 | 0 | 0 |

Brier gain includes the 1/100 fee. Diagnostic loss is one per error and
one half per abstention, with no fee. OTHER cannot be the issued diagnosis.
For a fraction e of arbitrary mass on the same worlds, the exact floor
is (1−e) times the minimum plus e times the worst world. The five positive
floors therefore require e strictly below about 28.55% or 27.68%,
respectively. These thresholds do not estimate the actual prior error.
Neither the diagnostic nor the Brier result is a guarantee of success
on an individual case.

## Applicability and reproducibility

GOL can constrain admissible hypotheses. ESKG can preserve evidence,
competing mechanisms and their validity intervals. Neither contract
supplies the missing distribution of membership among omitted mechanisms.
Absent a justified common instrument model, the response probability
can be anywhere in [0, 1]. A narrower bound needs independent measurements
for the relevant population, selection process, time and regime. Missing,
denied and revoked responses are not negative measurements. A scope,
model or evidence change requires a new authorized review. No service is
called, no purchase is executed and no host authorization is issued here.

1. Protocol commit `581c9b0b1c337fc1fec01b27b560421b1c681ac3`.
   Frozen code `063ff48397d53c6056de6f1221556be45cf54f37`.
   [Checks on this tree](https://app.buildbuddy.io/invocation/e28bbfae-047b-4ba5-9ee9-4ca28750a559)
   passed including both sensitivity test suites. A separate signed
   pre-execution manifest binds the independent reader and the comparison.
2. The [first scheduled attempt](https://app.buildbuddy.io/invocation/1fd5f128-ab04-451d-a9d4-fb58e4bf1fd6)
   ended with resource exhaustion, exit 34 and no verdict. Only the test
   size and requested memory changed at `040939a4eee8e94324fe7cad3fd6d804c128e85f`.
   The 6 GB request is not a measurement of peak use.
3. [BuildBuddy replay](https://app.buildbuddy.io/invocation/61f1ff51-d574-4c0a-842e-9ee0e8f2a01e)
   runs the explicit target `//benchmarks/science/causrca_eval:support_audit`
   once with test-result reuse off. Its offline test action receives only
   the frozen planning file as data. Regenerating it upstream is distinct
   from the audit action. The planning file must match SHA-256
   `91aebdcdfcab9810c48581e6953db464a5bccbed682692f7dabbe5bfb7e70a2d`.
   It never takes grades as input. No random seed or new population.
4. Verify the 894-byte aggregate `robustness.json` against SHA-256
   `5f39f2d5204876f0fe3a1310a0adccbcf024cdd10f2aee2c239dd65fc4daf1dc`.
   The independent reader (SHA-256
   `96507a6aa86ef2455736142f02d205400cbe21e046205240d8f7072ec74b524b`)
   scored every forecast against every one-hot target directly. Both
   calculations agree exactly on all cells, counts and rational thresholds.
   This checks arithmetic on shared inputs. It cannot establish independent
   empirical corroboration, transportability or absence of latent causes.
