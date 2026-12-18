# Decision Learning

Use **Decision Explorer** in Analytics to follow a choice from a signed
[optimization](optimization.md) to its consequences. **Evidence Explorer**
shows the original search, the protocol, each parent run, forecasts and
observations. The version you open determines the history you extend.

## Run a prospective evaluation

1. Open a deployed, isolated [Scenario Lab](scenario-lab.md) run by
   pipeline and step. Pin the run ID. Inspect active discovery findings,
   process diagnostics, sensitivity, the search proof and feasible
   alternatives. A stochastic search needs a finalist that passed
   independent simulation validation.
2. Before intervention, enter the population, outcome, direction, inclusive
   success threshold, cost weight and one to eight node IDs from the
   simulated outcomes. Set the observation horizon and grace period in
   milliseconds. Keep the default observational design unless the actual
   study randomized assignments. Record the evaluation method and version.
   Optionally pin the entity, exact causal study run and graph. The selected
   graph must contain an active hypothesis. The link documents assumptions
   and supplies no identification on its own.
3. Choose a filename accepted by this pipeline. Use **Record decision
   event** and open the new signed version. Record the externally approved
   alternative and its rationale. A deterministic study can retain another
   feasible candidate. A stochastic study can retain only the independently
   validated finalist. The original recommendation remains visible.
4. After the intervention, record the executed fraction and a reference to
   the external receipt. All three of recommendation, approval and execution
   are distinct. These are attestations. Galadril neither performs the
   intervention nor verifies a physical action or the assignment procedure.
   Avoid confidential text, credentials and direct identifiers.
5. Add observations individually, as a JSON array, or by authorized raw
   object key and lowercase SHA-256 of the exact JSON bytes. Use unique
   pseudonymous units and a pre-treatment context. Report the probability
   of assignment to the chosen arm for **both** arms. Use `null` for an
   unavailable propensity or outcome. A raw input remains revocable.
   Direct entries are declarations under the submitting principal.
6. Review prediction errors, missed targets, calibration, causal estimates
   and policy comparisons. Filter diagnostics by scope. Inspect a proposed
   replication when support is inadequate. The policy comparison uses the
   entire cohort even when the diagnostics view is filtered.
7. Choose **Freeze revision** before gathering independent evaluation
   outcomes. Submit those fresh units together in one batch. The evaluation
   closes that branch. Open the saved version to inspect both cohorts.
   A historical parent can start a different branch. Register that as a
   separate analysis and disclose repeated comparisons.

The observation time is UTC in the form and Unix milliseconds in JSON.
It must follow the execution event (or the freeze for forward evaluation)
and cannot exceed the server event time. The horizon applies to the time
of the outcome. The grace interval retains late outcomes for inspection.
An observation beyond grace is rejected. Missing and late observations
remain in history and cannot silently turn into successes. Record delayed
measurements when available and use a separate branch for corrections.

For the stochastic stock example, add a success measure on the root
(`level: 0`) with `statistic: "success"`, metric `stock` and success
condition `{"op":"le","threshold":2}`. Register that indicator with
direction `min` and threshold 2 on the matching root. Replace the sample
unit, node and timestamp with actual coordinates before recording.

```json
[
  {"unit":"pilot_01","node":"0123456789abcdef0123456789abcdef",
   "context":"normal","arm":"chosen","at_ms":1790000000000,
   "propensity":0.5,"value":4}
]
```

## Read the results

The built-in `paired_policy` version `1` separates four questions.

| Question | Evidence and limits |
|---|---|
| Did the forecast fit? | Timely observed values by node and arm give the mean, bias (forecast minus observed), MAE, RMSE and empirical success frequency. With attrition these describe respondents only. |
| Was the success forecast calibrated? | The Brier score averages squared probability error. A Wilson 95% interval screens each observed frequency against the fixed simulation estimate. Only a matching single-node stochastic validation measure at the terminal tick with the same indicator, direction and threshold supplies an estimate. A pooled or deterministic hit supplies none. |
| What changed because of assignment? | Within each node and context, the contrast is the chosen mean minus the reference mean in natural units. The overall estimate weights cells by their cohort sizes. Its conditional variance sums squared weights times the sum of the two sample variances divided by their respective arm sizes. |
| Which policy has higher value? | Net utility is the signed outcome (negated for minimization) less the protocol weight times the arm cost. Choose compatible per-unit costs. Decision-focused learning chooses the higher empirical utility per cell, retaining the chosen arm on ties. Compare this rule with always choosing the intervention and always retaining the reference. |

Causal comparisons assume random assignment, consistent treatment,
no interference, positive support, independent units, a fixed cohort mix
and context measured before assignment. Supply one known probability
strictly between zero and one per cell. At least two units in each arm of
every cell are needed to estimate variance. This is no power calculation.
Count each unit once across resolutions. The estimator abstains for
observational data, partial implementation, missing or late outcomes,
missing scope, invalid propensities, insufficient overlap or a change in the
set of contexts at validation. Changes in relative frequencies within that
set change the target mix. Review the counts.

Value of information estimates the gross gain from observing the context
and scope before choosing an arm, relative to the better constant choice.
It and regret use a within-cohort oracle and can be optimistic. Subtract
the cost of obtaining information separately. A gain of the **frozen**
rule on new units measures a different quantity. The review flag compares
that gain against the chosen arm with a nominal ±1.96 standard-error band.
Zero estimated variance, small cohorts and repeated screening warrant
particular caution. The screen does not correct for multiplicity or
uncertainty in the simulator.

The frozen revision also proposes per-arm mean and empirical success
estimates and conditional response contrasts. Positive MAE, Brier and
effect-error reductions mean lower loss on the new units. The last compares
against a noisy trial estimate. A sign reversal flags a mechanism for
investigation. No graph, simulator or production policy is rewritten.

## Reuse the evidence

Save **Decision evaluation** as an analytical dashboard. The source binds
the pipeline, revision, step and exact run. A plugin using the analytical
SDK can declare the same source with measure role `evaluated`. Use a
single grain such as `arm=@table.decision_metrics.arm`,
`node=@table.decision_metrics.node` and `error=@table.decision_metrics.mae`.
Check the version's phase before reusing a measure. A learning estimate
and its forward evaluation live in separate runs. Aggregating a frequency
or MAE across arms requires the corresponding counts.

An isolated downstream experiment can bind those fields as signed pipeline
inputs. An improved policy can suggest a new optimization draft that
prioritizes evaluated grid values while preserving paired costs, domains,
constraints and budgets. Review and import it into Pipeline Builder,
publish a new revision and rerun the search and validation. The ordering
is a search hint. It cannot implement a contextual policy or promote a model.
Historical evidence, published knowledge and operational state remain intact.

## Reproduce the checks

Use authenticated BuildBuddy execution with the repository's CI configuration.

```sh
bazel test --config=ci --config=ci-push --nostamp \
  //platform/amarth/tests:test_decision //platform/vision/tests/adapters:test_scenarios \
  //platform/vision/scientific_worker:test_scientific_worker //services/gateway:gateway_test \
  //platform/registry:registry_test //plugins/tests:frontend_contract_test \
  //front/dashboard:pipeline_test //front/dashboard:analytics_test
bazel test --config=ci --config=ci-push --config=release --nostamp \
  //tests/e2e:decision_discovery_test //tests/e2e:scenario_methods_test \
  //tests/e2e:scenario_lab_test
```

The deployed tests use controlled outcomes with known answers. Two detected
groups have effects −2 and +2 and a separate root cohort has no effect.
The pooled effect is zero. On new units the frozen rule improves utility by
2/3 and only the root carries a matching success forecast. Partial
execution and a missing queue outcome require abstention. In the stock
pilot the reference is 8 and the chosen outcome is 4 or 12 depending on
context. A rule using the intervention only in the first context reduces
average stock by 2 on fresh units. Neither context meets the threshold of 2,
despite a high predicted chance of success. These checks exercise signed
pipelines and access revocation with synthetic data. They establish no
field effectiveness.

A [BuildBuddy measurement](https://app.buildbuddy.io/invocation/daae26d3-38c0-4a39-9a68-70c1df60399a)
timed 31 warm pairs of learning on 64 units and scoring on 64 later units.
The median was 0.2468 ms, p95 was 0.2728 ms and the maximum was 0.2729 ms.
The test checks reproducibility after every pair. These numbers cover the
in-process estimator and exclude admission, serialization, storage and
network latency.
