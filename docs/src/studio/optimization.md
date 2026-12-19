# Optimization Studio

Which feasible intervention changes the outcome most, at what cost, and
under which assumptions? Optimization Studio searches the intervention
domains of a [Scenario Lab](scenario-lab.md) experiment. The only output is
a signed simulation report. No recommended assignment can be sent to a
device, a scheduling system or an operational sink.

## Start from a measured opportunity

1. Publish a GOL-bound isolated scenario with a numerical target and
   bounded mutable controls. Follow the first [Scenario Lab example](scenario-lab.md#publish-an-experiment)
   through the original upload. Open **Analytics**, find the pipeline and
   inference step in Scenario Lab and open the pinned run.
2. In **Optimization Studio**, inspect the scope, metric, value, priority
   and upstream levers. Vision reads active discovery findings, process
   diagnostics, measured intervention effects, target gaps and empirical
   risks from that authorized report. A leave-one-out effect is conditional
   on the other interventions. Only a declared causal intervention model
   carries causal semantics, subject to its recorded assumptions.
3. For an unmet target or nonzero risk, review the proposed problem.
   Vision walks the stage inputs and links backwards, preferring controls
   with measured effects in that scope. It proposes maximizing the observed
   frequency of satisfying the target jointly across selected nodes.
   Without a declared direction there is no automatic preference. A
   proposal never grants write rights or schedules a search.
4. Copy the proposed JSON into **Import a proposed problem** in the
   inference step of Pipeline Builder. Alternatively select **Configure
   optimization** to start with a bounded variable. Edit domains, windows,
   conditions, cost, objectives, constraints and validation effort.
   Choose **Apply to draft**. Check domain-specific restrictions such as
   integer capacities in the actual simulator. Save, publish and deploy
   a new revision. Upload the observations to this revision.
5. The first run evaluates the reference, comparison variants and a batch
   sequence. Review candidates, violations, cost, gain and the Pareto plot.
   Compare a chosen outcome with the reference across partition levels.
   Inspect the proof and open the exact run link before continuing.
6. In **Edit interventions** retain the variants, choose another allowed
   replay filename and select **Run scenarios**. The submission shows
   progress until a new signed checkpoint arrives. Replaying a checkpoint
   extends its search, even if comparison variants change. Replaying a
   completed search reuses its validation as well. Choose a new revision
   for a new objective, simulation method, authority or budget.

## Optimize a stochastic multiresolution experiment

Use the first Scenario Lab stock example and add this object as
`params.scenario.optimization`. The control editor accepts the same object.

```json
{
  "version": 1, "batch": 2, "evaluations": 2, "validation": 64,
  "cost_limit": 2,
  "decisions": [
    {"name":"drain","variable":"drain","values":[1,2,3,4],"costs":[0,1,2,3]}
  ],
  "objectives": [
    {"name":"peak","direction":"min","measure":{"metric":"stock","level":1,"aggregate":"max"}}
  ],
  "constraints": [
    {"name":"reliability","op":"ge","threshold":0.9,
     "measure":{"metric":"stock","level":1,"aggregate":"max",
                "statistic":"success","success":{"op":"le","threshold":6}}}
  ]
}
```

At tick four the expected stock in the higher-inflow region is
`4 × (4 − drain)`. The first two candidates miss the reliability limit.
The first checkpoint is indeterminate. On replay, drain 3 improves the
worst regional stock by four compared with drain 2. Drain 4 costs too
much and never enters the simulator. The finalist and reference use
64 fresh paired draws, independent of the 32 common search draws.
An empirical probability above 90% is a sample estimate. It cannot
establish a population guarantee. The validation set is never fed to a
solver. A failed validation leaves the selection empty without trying a
runner-up against the same draws.

## Move a bottleneck

In the [two-station example](scenario-lab.md#joint-interventions-and-a-moving-bottleneck),
also declare `serversB` mutable with limits 1 and 2. Keep the queue, joint
intervention stage, baseline and original variants. Add this problem.

```json
{
  "version":1,"batch":2,"evaluations":6,
  "decisions":[
    {"name":"upstream","variable":"serversA","values":[1,2,4],"costs":[0,1,3]},
    {"name":"downstream","variable":"serversB","values":[1,2],"costs":[0,1]}
  ],
  "objectives":[
    {"name":"time","direction":"min","measure":{"metric":"makespan"}},
    {"name":"price","direction":"min","measure":{"metric":"cost"}}
  ]
}
```

| A | B | Completion time | Cost | Non-dominated |
|---:|---:|---:|---:|:---|
| 1 | 1 | 82 | 0 | Yes |
| 1 | 2 | 82 | 1 | No |
| 2 | 1 | 44 | 1 | Yes |
| 2 | 2 | 43 | 2 | Yes |
| 4 | 1 | 44 | 3 | No |
| 4 | 2 | 25 | 4 | Yes |

At four upstream servers the mean downstream wait rises to 9.5.
Doubling downstream capacity removes that wait. The last job arrives at
19 and requires 4 + 2 units of service, so 25 is a physical lower bound.
This allocation reaches it. The frontier retains all four tradeoffs.
Utility with equal weights prefers 25 + 4 over the three other sums.

## Interpret the evidence

- Each decision commits to one listed value, optionally for a specific
  `node`, inclusive ticks `at` through `until` and a condition `when` on
  previous state. An absent scope applies the policy jointly to all
  selected nodes. Links carry effects between nodes one tick later.
  Overlapping assignments are rejected. Each cost is paid once, even
  when a condition never fires.
- Select an observed metric or `cost`. Select one node, a depth, or all
  selected scopes and a tick (default final). Across scopes, `aggregate`
  is `min`, `max` or unweighted `mean`. Avoid pooling nested populations
  when interpreting a population total. Across replications, `statistic`
  is the mean, empirical minimum, empirical maximum or fraction meeting
  a threshold. Worst-case protection covers only the evaluated contexts
  and draws. Standard errors describe the underlying sample mean or
  success fraction before target transformation.
- Every outcome constraint is mandatory. A higher utility cannot erase a
  violation. Utility sums positive weighted values for maximization and
  negated values for minimization. A target minimizes absolute deviation.
  Gain always compares with the matching cohort baseline. Choose weights
  in compatible units. Non-dominance uses individual objectives before
  weighting. Ties remain on the frontier.
- `optimal` and `infeasible` require complete deterministic enumeration
  including proven cost exclusions. `pareto` denotes a complete
  deterministic frontier. `approximate` identifies an admissible selection
  with incomplete coverage or sampling uncertainty. `indeterminate` means
  there is no validated selection and no infeasibility proof. Feasibility
  and membership of the measured frontier remain visible per candidate.
- The report carries the published problem, scenario reference, solver
  version and capabilities, measurements, round ordinals, rejected costs,
  selection, validation and proof digest. Use the authorized ESKG event
  and the pipeline, revision, step, run, problem, proof and ordinal together
  when linking later decisions. A candidate ID alone has no global meaning.
  Preserve the observation and the simulation separately in learning data.
  No LLM computes evidence or ranks policies.

Reactive Analytics can project the single simulated grain
`@table.scenario_solutions`. Example fields are
`arm=@table.scenario_solutions.scenario`,
`capacity=@table.scenario_solutions.decision_upstream` and
`duration=@table.scenario_solutions.objective_time`. A row is one measured
search candidate. `feasible`, `frontier` and `selected` are integer flags.
Validation remains a separate cohort in the pinned report. Cross-grain
joins to actual outcomes are forbidden.

## Execution and extensions

Registry admits a single GOL input, an inference step and a terminal
report. Gateway checks deployed bindings, origin, ingest and current
evidence access before replay and authorized reads. Only variants can
travel in the replay control. Vision reconstructs memberships and uses
the already-loaded estimator. Amarth prepares each kernel once, processes
bounded waves in replica order and checks cancellation before scheduling
more work. Independent jobs can run on separate Ray actors. One search
keeps its policy decisions, linked scopes and paired draws on one worker.
A cancelled or failed invocation publishes no partial recommendation.
Resume from the last successful authorized report. There is no durable
checkpoint inside an uncommitted batch.

The original work budget covers the comparison arms including ablations,
simulation horizon, scope count, replications and declared method work.
The optimizer reserves both validation arms first and spends the remaining
units on batches. The cost cap is independent of this compute quota.
The hard cap uses exact sums of the canonical decimal representations
of the admitted costs. Reported costs and numerical objectives use
floating-point values.
Use up to eight decisions of 64 values each, a product up to one billion,
four objectives, eight constraints and eight candidates per wave.
Each lineage records at most 64 proposals. The enclosing 128 KiB report
limit still applies. Reduce outcomes, scopes or candidates for large
reports. Raising the solver limit cannot raise storage or execution quotas.

`enumerate` walks the product with the last dimension varying fastest.
`adaptive` starts with separated coordinates, then reduces axis strides
around promising assignments with a deterministic fallback. Provide the
values in a meaningful order. Both use the same simulator and checks.
Implement an additional `amarth.optimization_contract.Solver` on a trusted
estimator through `optimization_solvers()`. Declare a versioned contract,
check support and return a bounded tuple of distinct unvisited ordinals
from the problem and search-only progress. No import path, IO capability,
authority handle or validation sample is supplied. The engine verifies the
batch and determines every result status.

| Evaluated option | Fit for these workloads |
|---|---|
| [HiGHS](https://highs.dev/) | LP, MIP and QP are useful for algebraic subproblems. Arbitrary stage responses lack a certified linearization. |
| [OR-Tools CP-SAT](https://developers.google.com/optimization/cp/cp_solver) | Good for integer scheduling. Mapping stochastic trajectories to integer constraints would change the present problem. |
| [Pyomo](https://pyomo.readthedocs.io/en/stable/getting_started/solvers.html) | An algebraic modeling layer still needs an appropriate solver and a symbolic model. |
| [pymoo NSGA-II](https://pymoo.org/algorithms/moo/nsga2.html) | Population search can approximate larger fronts. These short bounded runs can retain every measured point directly. |
| [Optuna](https://optuna.readthedocs.io/en/stable/tutorial/20_recipes/009_ask_and_tell.html) | Ask/tell fits a future sampler adapter. The current finite search needs no separate study storage. |
| [Ray Tune](https://docs.ray.io/en/latest/tune/index.html) | A trial scheduler would duplicate admission and checkpoint ownership. Vision already distributes authorized jobs. |

These are integration assessments. The two built-in traversals need no
additional numerical runtime. Neither proves a continuous optimum.

## Check the implementation

Run the following targets with the repository's authenticated BuildBuddy
configuration. The live scenarios require Docker-capable remote workers.

```sh
bazel test --config=ci --config=ci-push --nostamp \
  //platform/amarth/tests:test_optimization \
  //platform/vision/tests/adapters:test_scenarios \
  //platform/vision/tests/adapters:test_distributed_scenarios \
  //platform/vision/scientific_worker:test_scientific_worker \
  //platform/registry:semantics_test //front/dashboard:pipeline_test
bazel test --config=ci --config=ci-push --config=release --nostamp \
  //tests/e2e:scenario_methods_test //tests/e2e:scenario_lab_test
```

The independent allocation oracle maximizes `3x + 2y` for integer choices
from zero through four with `x + y ≤ 5`. Allocating four units to x and one
to y attains 14, the upper bound `2 × 5 + 4`. Across all cost caps from
zero through eight, both traversals must match the analytic frontier.

A [BuildBuddy measurement](https://app.buildbuddy.io/invocation/0081520c-261a-4897-96ef-bfcc770ae1cf)
used 25 assignments, six cost exclusions, 32 search replications, 128
validation draws, one node, one tick and two worker threads. After warm-up,
31 repetitions on a Linux x86-64 executor gave these in-process times.

| Path | Median ms | p95 ms | Maximum ms |
|---|---:|---:|---:|
| Adaptive search | 22.17 | 22.64 | 23.83 |
| Reuse completed checkpoint | 0.50 | 0.58 | 0.65 |

The test compares candidate evidence on every iteration. These timings
exclude startup, storage, network, authorization and serialization.
