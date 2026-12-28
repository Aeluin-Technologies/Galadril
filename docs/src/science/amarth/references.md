# Research and reproducibility

The unit of review is a claim for a stated population, design and estimand.
Peer review concerns a paper. An official implementation supplies a comparison
point. An independent experiment challenges a claim on a particular design.
Only a recorded execution on the relevant revision counts as an Amarth result.

## Starting points

| Question | Reference or primary artifact | Required distinction |
| --- | --- | --- |
| Is the effect identified? | [Shpitser and Pearl](https://jmlr.org/papers/v9/shpitser08a.html) | Preserve the query level and the allowed inputs. Record an obstruction separately from a missing implementation or an external exception. |
| Whose effect varies? | [Wager and Athey](https://arxiv.org/abs/1510.04342), [DoubleML](https://docs.doubleml.org/stable/) | Define the conditional target, assignment and support before fitting. Separate forest inference, orthogonal scores and subgroup validation. |
| What does a change of environment test? | [Peters, Bühlmann and Meinshausen](https://arxiv.org/abs/1501.01332), [Mooij, Magliacane and Claassen](https://jmlr.csail.mit.edu/papers/v21/17-123.html) | ICP needs a specified invariant response mechanism. JCI models context variables and their assumptions. A temporal split establishes neither. |
| What context is observed? | [Huang, Zhang et al.](https://arxiv.org/abs/1903.01672), [Günther, Ninad and Runge](https://proceedings.mlr.press/v216/gunther23a.html) | Bind the source of heterogeneity, dataset membership, time axes and observed or proxy contexts. Preserve uncertainty in edge marks. |
| What latent object is recoverable? | [Schölkopf et al.](https://arxiv.org/abs/2102.11107) | Name the equivalence class and measurement assumptions before interpreting a factor or transporting it. |
| Which outputs can the data grade? | [CausalRivers](https://arxiv.org/abs/2503.17452) and [repository](https://github.com/CausalRivers/causalrivers), [causRCA](https://zenodo.org/records/15876410), [ACIC 2016](https://github.com/vdorie/aciccomp) | Grade river connectivity separately from lags, real normal operation separately from simulated faults, and sample ATT separately from population ATE. |

## External evaluations and benchmark designs from 2025 and 2026

| Evidence | What it challenges | Reproducible control |
| --- | --- | --- |
| [Gamella, Bing and Runge, ICML](https://proceedings.mlr.press/v267/gamella25a.html) | The methods evaluated failed to recover known factors on a controlled optical experiment. Most also failed the simplified synthetic comparison. | Use the [authors' code and data instructions](https://github.com/simonbing/CRLSanityCheck). Compare against known inputs up to an agreed equivalence. Withhold semantic names if multiple transformations fit. |
| [Herdeanu et al., NeurIPS](https://proceedings.neurips.cc/paper_files/paper/2025/hash/39a3f7dc00e4723a5ca7808b04fc4d4f-Abstract-Datasets_and_Benchmarks_Track.html) | CausalDynamics supplies reference graphs for dynamical systems. Sampling and nonlinear coupling can change what a lag screen recovers. | Freeze system, integration interval, observation cadence and noise. Evaluate lag and aggregate adjacency separately. Use these as additional synthetic controls alongside real river observations. |
| [Stein et al., ICLR](https://proceedings.iclr.cc/paper_files/paper/2025/hash/a205fda871b0f6c1e18a7ad7325eb6cf-Abstract-Conference.html) | Natural networks and floods challenge stationarity. Nearby gauges can share a basin and a time history. | Keep development, regional evaluation and flood shift separate. Report station overlap. A shift in the observed distribution is insufficient evidence to replace a mechanism. |
| [Stein et al., ICLR 2026](https://proceedings.iclr.cc/paper_files/paper/2026/hash/7d90f1e2591685c286d5d4b014b8c0f8-Abstract-Conference.html) | TCD-Arena evaluated temporal discovery under 33 types of assumption violation. The authors overlap with CausalRivers. Count it as a different synthetic design, not an independent replication of the river results. | Pin the [benchmark and its provider code](https://github.com/TCD-Arena/TCD-Arena). Start from the same graph and seeds, vary one violation at a time and retain all failures. Track orientation, self-history, false positives and abstention by severity before studying compound shifts. |

## Additional methods and falsification criteria

These are peer-reviewed proposals. None of the following rows claims an
independent reproduction or activates a provider.

| Publication | Assumption or object at risk | Admission decision or challenge |
| --- | --- | --- |
| [Z. Gao, AISTATS 2025](https://proceedings.mlr.press/v258/gao25d.html) | The individual counterfactual needed to score a conditional effect is missing. An estimated evaluation target introduces uncertainty of its own. | On synthetic data score both estimators against the known target. On observational data do not rank them by marginal intervals. Require a justified paired risk comparison with uncertainty. The current descriptive difference has no such interpretation. |
| [Lanners et al., NeurIPS 2025](https://proceedings.nips.cc/paper_files/paper/2025/hash/dd4e79c2228c43954cc074abf2f85a07-Abstract-Conference.html) | Trial comparability and observational exchangeability can fail together. | Predeclare plausible violations for both. Report the region where a sign is defensible. Withhold a point estimate when only a bound survives. |
| [Chen and Oberst, UAI 2025](https://proceedings.mlr.press/v286/chen25b.html) | An older randomized trial evaluated a particular decision aid. | After a method change, challenge whether the earlier trial supports the revised policy under the required response assumptions. Keep the prior result tied to its original method. |
| [Balsells-Rodas et al., ICML 2025](https://proceedings.mlr.press/v267/balsells-rodas25a.html) | A changing latent state can explain apparent nonstationarity. | Preserve this rival alongside a mechanism change. Seek separately measured regime indicators and repeated transitions. |
| [Montagna, ICLR 2026](https://proceedings.iclr.cc/paper_files/paper/2026/hash/171ffe2c4231b96db4d203ffdce49cde-Abstract-Conference.html) | Identification requires sufficiently distinct changes in Gaussian noise statistics under invariant mechanisms in the stated profile. | Compare a noise-only intervention with an altered structural function. The number of sites alone never qualifies an orientation. |
| [Popescu et al., ICML 2026](https://proceedings.mlr.press/v306/popescu26a.html) | Context may itself respond to the system. The proposed procedures use persistence or sparsity. | Challenge a policy triggered by the outcome. Reject its use as an exogenous environment. Record any endogenous-context analysis as a separate profile. |
| [Bjelac et al., CLeaR 2026](https://proceedings.mlr.press/v323/bjelac26a.html) | Outcome observation and assignment may both be selective. | Report outcome availability by arm and design stratum. Stress selection separately from treatment overlap, even with well-behaved fitted propensities. |
| [Kim et al., UAI 2026](https://proceedings.mlr.press/v337/kim26e.html) | Even with volume-preserving mixing, sufficient variability and model alignment, internal auxiliaries can leave within-subspace ambiguity. | Test transformations preserving the observation law. Withhold interventions on individual coordinates when they give conflicting predictions. |
| [Wen et al., ICML 2025](https://proceedings.mlr.press/v267/wen25b.html) and [Gao, Fawkes and Sejdinovic, ICML 2026](https://proceedings.mlr.press/v306/gao26i.html) | Coverage and expected information about a particular effect answer different acquisition questions. | Freeze a measurement budget and a target population. Compare equal-cost random sampling, coverage and effect-targeted acquisition on held-out effects. Require a predictive model for information gain. Never dispatch an intervention. |

## Evidence from this branch

The following checks are bounded to their stated revisions. Full receipts,
including adverse results, belong with the [qualification protocol](qualification.md).

* The [tree-checked run](https://app.buildbuddy.io/invocation/9cf4a344-d0bd-4f29-bb3a-66278b1b058a)
  on `914a0780d44c4d38c7aaead8391aa3281c795788` passed
  [28 targeted checks](https://app.buildbuddy.io/invocation/60fb82bd-dd10-40bf-af9c-9d7191c23be4)
  and [five oracle targets](https://app.buildbuddy.io/invocation/3e053d06-e1ee-46d1-82dd-5e859f9d4060).
  The finite panel yielded 1,536 functionals and 512 obstructions. Its maximum
  absolute numerical discrepancy was 2.054 × 10⁻¹⁵. The earlier 88 external
  IDC exceptions remain unresolved. The panels answer different questions.
* The separate [historical Linux replay](https://app.buildbuddy.io/invocation/f2636a05-3d92-457a-a453-c27bbf0b906a)
  on `7904f9301a47ebc110694d57f3c6b9c5dd62758d` failed two of eleven targets.
  Probe changed from 4 true positives, 32 false positives and 5 misses to
  6, 38 and 3. F1 changed from 0.178 to 0.226 while directed SHD rose
  from 36 to 40. Upstream gCastle SHD uses a different convention.
  The maximum absolute MAE difference was 7.82 × 10⁻¹⁴ across 20 paired
  method results from 10 of 15 station windows. Five incomplete-input
  records represent ten missing method results. One record covers a
  three-station panel with both methods. This was an exposed regression.
* [First recalculation](https://app.buildbuddy.io/invocation/9f032816-02d1-442d-a695-500c3b014597)
  and [second recalculation](https://app.buildbuddy.io/invocation/79a7197a-37d1-4387-aec4-ce5a7971db62)
  used the same historical revision. All 13 selected remote actions missed
  the cache in both runs and produced identical digests across runs. Only
  seven have corresponding historical digests. One matched and six differed.
  Repetition on Linux leaves the original discrepancy unresolved.
