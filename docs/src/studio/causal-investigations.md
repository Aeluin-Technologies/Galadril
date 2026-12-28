# Causal investigations

An investigation estimates a specified change in an outcome under a stated
model. Start with a question and an observation unit. A process transition,
a GOL relationship, a partition dependency and a predictive probability each
have different meanings. None supplies the assumptions needed to identify an
intervention.

## Configure a study

1. Publish the observation, transfer and state contracts for a causal step.
   Add `field investigation: Option<String>;` to the GOL `CausalRun` entity.
   Grant the field only to principals allowed to inspect complete evidence.
   This signed JSON document contains the design, method versions and results.
   The existing summary and chatbot release exclude it.
2. In Studio's pipeline editor select the native causal step. Bind the state
   and transfer symbols, choose the schedule, set the target to `entity:<id>`,
   and specify the bucket and lookback. Use the actual state type and scalar
   names of the published observations. Assign short names without dots to
   the variables used in the graph.
3. Apply the investigation, verify the response and publish the bound pipeline.
   The worker accepts the plan from the deployed step. The run command cannot
   supply code, scientific implementations or an alternative graph.
4. In Analytics open **Explore causal studies**, enter the entity ID and
   optionally pin the 64-character run key. Choose a graph and scale, follow
   a directed pair or select an evidence type. Save the linked dashboard to
   keep that exact selection. Leave the key empty to follow the latest run.
   Every refresh rechecks entity access, GOL release and the signed scope.
   A missing study on the latest run requires an explicit historical key.

The following `params.investigation` compares a measured common cause with a
competing explanation involving an unobserved one. Set
`amarth_target_outcome` to `Measurement.y`. Choose control and intervention
values inside observed support.

```json
{
  "version": 1,
  "variables": [
    {"name":"z","feature":"Measurement.z"},
    {"name":"x","feature":"Measurement.x"},
    {"name":"m","feature":"Measurement.m"},
    {"name":"y","feature":"Measurement.y"}
  ],
  "treatment":"x", "outcome":"y", "control":0, "intervention":1,
  "graphs":[
    {
      "name":"measured",
      "assumptions":["causal_sufficiency","linear_additive","independent_errors"],
      "edges":[
        {"source":"z","target":"x"}, {"source":"z","target":"y"},
        {"source":"x","target":"m"}, {"source":"m","target":"y"},
        {"source":"x","target":"y"}
      ]
    },
    {
      "name":"hidden", "latent":["u"],
      "assumptions":["linear_additive","independent_errors"],
      "edges":[
        {"source":"u","target":"x"}, {"source":"u","target":"y"},
        {"source":"x","target":"y"}
      ]
    }
  ],
  "scales":[1,2], "discovery_lag":2, "resamples":64, "seed":0
}
```

For a revision set `previous_run` to a successful study on the same tenant and
target. Copy retained and rejected graphs into the new plan. Give rejected
ones `"status":"invalidated"`. Vision checks the signed predecessor with a
fresh read permit and derives a new identity from the admitted evidence,
plan, occurrence, predecessor and GOL generation. Prior successful runs
remain intact. An invalidated graph has no new estimates.

Publication must fit the GOL proposal limit (128 KiB for the complete
value), the dependency budget (4,096 live obligations) and the existing
64 KiB transport limit on signed receipts. A receipt that exceeds its
wire budget as JSON can use a versioned zlib envelope. Gateway authenticates
the envelope before bounded decompression and rechecks every dependency on
release. Existing JSON receipts remain readable. Roll out compatible Gateway
readers before sharing large receipts across replicas. An oversized
proposal, excess dependencies or an unrepresentable receipt fails closed.
Each state inherits visibility requirements on the other writes from its
producer as well as the raw input and schema. In the integration setup,
[160 separately signed uploads](https://app.buildbuddy.io/invocation/73f2b3be-5dbe-4744-b9e4-0bc8d0226b70)
inherited 10,840 distinct obligations. Gateway denied the operation at
`provenance_budget` and no run was persisted. This diagnostic run used
additional test instrumentation for counts and phase names. The maximum
number of inputs depends on their lineage. A limit on sample count alone
cannot guarantee a successful publication. The Gateway boundary test
verifies the round trip of 4,096 obligations and rejection at 4,097.

## Choose a defensible scope

- `feature` selects `observation_type.scalar`. A variable's optional `node`
  restricts observations to one admitted object. A selection cannot expand
  the ESKG scope. Without a node selector the unit is the mean across selected
  observations in a bucket. Use separate selectors for cross-object effects.
- A [process measurement](process-intelligence.md) can enter through the
  step's `partition_input` alongside ESKG features. Pin the pipeline, revision,
  step, run history, node, alias and measurement table. For example, use
  `"measurement":{"table":"summary","columns":["processing_ms","events"]}`
  with `"alias":"flow"` and bind `flow.processing_ms`. Use a numeric
  single-row table from the same authorized discovery track throughout.
  Each step admits one such track. A series of scalar discovery findings also
  supports `alias.value` and `alias.support`. An investigation
  needs an entity target for authorized replay in Studio.
- If one source record captures several independent units together, declare
  their suffixes with `"independent_units":["u0","u1"]`. In this mode
  `Measurement.x` and `Measurement.y` refer to `x_u0` paired with `y_u0`
  and `x_u1` paired with `y_u1` in that record. Only complete units enter
  the analysis. There is no join across records, objects or source types.
  Supply up to 16 distinct suffixes. The Vision observation path accepts
  up to 16 scalar fields in total. The sample cap applies to individual
  units. Use one scale, no time lags or temporal discovery, and independent
  sampling. Repeated measures on one person are generally dependent.
  Use this mode only when the acquisition itself has a common scope of
  authorization. Never regroup separately governed inputs to change access.
- Each scale is a positive multiplier of the base bucket. Means use the
  admitted observations in each interval. Missing buckets remain missing.
  Variable `lag` counts elapsed scaled buckets before the response, which
  must be contemporaneous. A parent cannot occur after its child.
  Aggregate effects and individual effects are distinct estimands.
- Search ranks associations over explicitly declared variables and scales.
  Set `discovery_lag` from 1 to 6 to screen regular time series with
  [Tigramite PCMCI](https://github.com/jakobrunge/tigramite).
  The strongest supported lag per directed pair is retained and ranked by
  adjusted p-value. Interpret the linear partial correlations under the
  documented stationarity, faithfulness and noise assumptions. With
  `graphs: []` search produces candidates and an identification abstention.
  Review a candidate and the assumptions before including it in a revision.
- Set `max_samples` to cap the latest occupied buckets (default 4096,
  maximum 8192) and `max_candidates` for each search (default 6, maximum
  12). To screen objects within the admitted slice, set `max_objects`
  from 1 to 32. Search takes the most frequently observed objects and
  ranks within-object correlations. A scope row carries a pseudonymous
  `sha256:` key in `detail`. Copy the key into `node` to investigate that
  object with a new run under fresh authorization. The design allows
  2–12 variables, 4 graphs of up to 20 edges each, 3 scales up to 96
  and 32–256 resamples. The worker also enforces joint
  fit, sample and record bounds. Enumeration never searches unrelated
  entities or deployments.

## Read the evidence

| Evidence | Meaning |
| --- | --- |
| Hypothesis | Submitted direction and assumptions, including invalidated graphs |
| Association or discovery | Pearson correlation or partial correlation at a lag |
| Identification | Conditional on the supplied DAG and assumptions, or an explicit abstention |
| Direct, indirect and total | Contrast under the additive structural equations for the chosen change in treatment |
| Intervention | Mean response under the intervention across observed units |
| Counterfactual | Response for the last complete unit preserving its factual disturbances |
| Attribution | Signed contribution of a node's fitted disturbance to the latest response deviation from its mean |
| Placebo | Null contrast range after permuting treatment residuals or circularly shifting a series |
| Sensitivity | Absolute contrast change when omitting the adjustment |
| Robustness | Independently fitted backdoor regression contrast or CATE dispersion |
| Comparison | Difference between competing contrasts at one scale, flagging disjoint intervals |
| Heterogeneity | Change in conditional contrast per unit of the modifier |

The additive adapter checks the DAG and [DoWhy identification](https://www.pywhy.org/dowhy/v0.8/user_guide/effect_inference/identify.html).
It fits linear mechanisms and sums products along all directed paths.
The direct coefficient and remaining paths decompose the contrast when
there are no interactions. [DoWhy GCM](https://www.pywhy.org/dowhy/v0.13/dowhy.gcm.html)
replays observed disturbances. Joint refits of the equations supply 95%
percentile intervals. Choose `block_size` above one for contiguous stationary
series and justify the block length. The default assumes independent units.
Intervals describe parameter and resampling uncertainty conditional on the
graph. They exclude structural uncertainty and future outcome noise.

With `modifier` set, supply a pre-treatment predictor of the response.
[EconML LinearDML](https://www.pywhy.org/EconML/spec/comparison.html)
uses cross-fitting with bounded LightGBM nuisance models. This route needs
128 complete independent units and linear effect modification. It reports
the conditional slope, mean contrast and dispersion. It omits decomposition
and factual replay. The probability column carries a p-value or a PCMCI
adjusted q-value as indicated by the method. It never indicates the chance
that a hypothesis is true.

Shared latent causes, missing assumptions, unsupported contrasts, sparse
data or singular mechanisms lead to abstention. A private exogenous latent
disturbance can be absorbed into the noise of its sole child. The checks
cannot establish causal sufficiency, adequate overlap in every stratum,
exchangeability across objects or stability across scales. In search v2 a
numerical comparison requires one total per graph from the same supported
method and estimand on identical ordered complete buckets. An estimated
total requires a preceding identification decision for that contrast in
the same method response. Each provider sees a separate numerical copy.
An unbound extension or ambiguous pair yields a comparison abstention.
Disjoint marginal intervals flag a descriptive difference for review.
They supply no joint test of the contrast and cannot refute a graph.
Check cohort composition and missing data before interpreting the result.
Matching row counts alone cannot authenticate a provider's actual fit.

## Reuse in plugins

An installed plugin can contribute this dashboard source.

```json
{"id":"study","label":"Evidence","grain":"study_record","input":{
  "kind":"causal","fields":["model=@study.graph","claim=@study.kind",
  "decision=@study.status","effect=@study.value","cases=@study.samples"]
}}
```

The host supplies the authorized entity and run. Other fields under
the `@study.` prefix are `run`, `source`, `target`, `method`, `detail`,
`scale`, `lag`, `lower`, `upper` and `probability`. Keep one grain per
source. Count records and filter by scope. Summing effects across graphs
or duplicating counts across estimates changes their meaning.

Scientific packages implement `amarth.experiment.ScientificMethod` and
declare capabilities, requirements, assumptions, identification,
estimation and evaluation in `Method`. A trusted composition root supplies
implementations to `investigate`. The plugin descriptor cannot import code
into Vision or grant access to evidence.

## Verification and cost

[BuildBuddy run 7368abb4](https://app.buildbuddy.io/invocation/7368abb4-c445-4c03-bad2-3ef570a68f14)
ran `//platform/amarth/tests:test_study` on a Linux x86-64 executor.
This is a fixed-seed synthetic mediation experiment with 500 admitted
observations, one graph, 64 joint refits and 64 placebo permutations per
scale. Each configuration warms the in-process scientific libraries once
and repeats the full calculation seven times on one worker, checking
identical output. The known unit effect is 6 and the observed estimate
was 6.0909.

| Bucket widths | Median | Range | Report size |
| --- | ---: | ---: | ---: |
| 1 | 41.33 ms | 35.14–50.83 ms | 8,756 bytes |
| 1 and 2 | 60.35 ms | 54.82–73.39 ms | 15,688 bytes |

These timings exclude process startup, delivery, authorization, database
access, report serialization and browser rendering. They cover one small
model and cannot predict tenant latency or tail performance. Reproduce
with `bazel test --config=ci --nocache_test_results --test_output=all //platform/amarth/tests:test_study`.

[A second run](https://app.buildbuddy.io/invocation/3f7f7ba5-9702-4e9d-bc0a-1e2cbc3e38d3)
measured 23.64 ms and 51.78 ms respectively after the calibration test.
The variation across workers and warm-up histories matters.

### Calibration

The calibration test uses 128 generated data sets with seeds 0 through
127. It draws 500 independent standard normal values for each of the
common cause and the three error terms. Each unit follows
`x = z + e1`, `m = 2x + e2` and `y = 3x + 1.5 * m + z + 0.1 * e3`.
Increasing x from −0.5 to 0.5 has a total effect of 6. The unadjusted
population regression would yield 6.5. Both scales reuse the same
observations and 64 bootstrap refits with resampling seed 0.

| Bucket width | Units | Mean error | Mean absolute error | Intervals containing 6 |
| --- | ---: | ---: | ---: | ---: |
| 1 | 500 | +0.00866 | 0.03518 | 119/128 (93.0%) |
| 2 | 250 | +0.01480 | 0.05587 | 112/128 (87.5%) |

The nominal 95% percentile intervals undercovered in this experiment,
especially after aggregation. Treat them as approximate and evaluate
coverage for the intended design. The paired alternative graph with a
shared hidden cause produced 256 abstentions and zero estimates.

### Pipeline checks

The same suite exercises a known interaction with a slope of 3, a lagged
cross-object mechanism, competing hypotheses and hidden confounding.
`//platform/vision/tests/causal:test_runner` additionally reconstructs
32 process reports and checks that a 10 ms change in waiting time yields
a 30 ms processing contrast on both the original and paired buckets.
`//tests/e2e:causal_investigation_test` checks the live publication path
with opposing direct and mediated effects of +1.5 and −1.25, expected
total +0.25, signed replay, denial to a second user and Chromium.

`//tests/e2e:causal_heterogeneity_test` publishes a second pipeline with
32 acquisitions of five independently randomized units each and six
unrelated acquisitions. The test verifies both the 32 signed input
observations and the 160 distinct samples in the estimates. Its response is
`(2 + 3z)x + z + noise`, with balanced groups `z = ±1` and independently
randomized exposure. It checks both the mean contrast (2) and the slope
of the conditional effect (3) after cross-fitting, and verifies that no
mediation or individual counterfactual is inferred from this estimator.

Both deployed pipelines compare the authorized analytical snapshot with
the signed run and verify denial for a second user even with a known
snapshot. The mediation test accepts absolute errors up to 0.05 on
each contrast. The interaction test accepts 0.55 on the mean and slope.

| BuildBuddy deployment | Environment and scenario | Scenario phase | Signed receipt |
| --- | ---: | ---: | ---: |
| [Mediation and Chromium](https://app.buildbuddy.io/invocation/ea5337bd-0106-4b9c-9398-ec1bab102d61) | 1,060.18 s | 408.41 s | 54,910 bytes |
| [Effect modification](https://app.buildbuddy.io/invocation/83ae5177-7059-4539-93b5-c0488f58c4a5) | 839.37 s | 279.57 s | 57,971 bytes |

The first duration includes image imports, configuration and core startup.
The scenario phase includes publication, input uploads, ingestion, authorization,
estimation and assertions. Only the mediation scenario opens Chromium.
These are single remote Docker runs over synthetic inputs, with no estimate
of production throughput. Rerun each target with `bazel test --config=ci
--config=release --nocache_test_results` and inspect its
`integration-performance.json` artifact.
