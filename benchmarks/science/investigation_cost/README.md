# Cost of revising an Amarth study

This development benchmark asks how much work the existing
[scalar study](../../../platform/amarth/INVESTIGATION.md) can avoid when
the caller retains exact predecessor documents. It compares two ways to
use the same Amarth build. The deployed service may already have the
predecessor. Only a separate service benchmark can estimate its speedup.

## Workload frozen before the first measurement

One chain has five consecutive windows with 64 independent rows each.
For each seed draw independent standard normal Z, U and V per row, set
X = Z + U and Y = Z + bX + V. The coefficient b starts at 2 and changes
to −2 for the last two windows. The worker always fits a fresh current
window. It receives no change point, and this workload does not grade
change detection. Its scalar design requests the contrast +0.5 versus
−0.5 with one scale, 32 bootstrap draws and two competing graphs.

The adjusted graph Z → X, Z → Y, X → Y uses the additive Amarth adapter
and DoWhy. The second graph has an unmeasured common cause of X and Y.
Its expected refusal makes silently dropping unresolved hypotheses a
benchmark failure. The assumptions supplied to exercise the provider
gate cannot make the hidden backdoor admissible.

At each depth from zero through four, compare the following strategies.

* Rebuild the entire prefix from its original observations, including
  the new window. Verify each regenerated predecessor against its original.
* Retain the immutable prefix and fit only the new window.

Both pay for the first study, plan each successor with the original
document and recheck every transition in the resulting prefix. Validate
the initial report separately. Count all 15 or 5 study calls. Check every
issued document byte for byte between strategies, including refusals,
decisions, roster commitments, intervals and predecessor bindings. A
matching final answer cannot compensate for a different earlier finding.
There is no outcome cache across chains.

## Execution

Run the following targets on a Linux BuildBuddy remote runner. Keep the
signed source revision, dependency lock digests, invocation and child
execution ID with the outputs.

```sh
bazel test --config=ci --config=ci-test --nocache_test_results \
  --noremote_local_fallback --strategy=TestRunner=remote \
  //benchmarks/science/investigation_cost:contract_test \
  //benchmarks/science/investigation_cost:profile
```

Request eight vCPUs and 32 GiB. Inspect both runner and execution worker
limits before comparing runs. Keep other hardware in separate evidence.
Use one process, one math-library thread, and pools of one and four
Python threads. Use the same seeds 0 through 99 in both pools. Submit
four chains at a time to each strategy and alternate the leading strategy
by batch. Keep first use separate. Wall times include queueing from
submission to completion. Record service times, queue delay, per-depth
latency, batch CPU time, peak process RSS, report bytes, and achieved
chain throughput. Percentiles use nearest ranks. A hundred chains make
the 99th percentile especially sensitive to single delays. A finite
batch has no steady-state arrival-rate interpretation.

Synthetic input generation and comparison between strategies sit
outside the timed path. The path starts with already admitted windows.
Preparation, fitting, planning, serialization and transition replay
are included. RSS high-water marks are shared across strategies.
The profile has no ESKG persistence, authority calls, network transfers
or production tenant data. The SHA-256 document identifiers here are
local fixture keys. They supply no authority. The harness must never
be used to serve cached results. Any disagreement or unfinished run
invalidates a saving claim. Investigate latency regressions above 10%
before recommending a change.

## Follow-up to the thread regression

The [initial measurements](RESULTS.md) found lower throughput with
four Python threads. Freeze an exploratory comparison of one thread
and four spawned worker processes in the separate manual target
`//benchmarks/science/investigation_cost:parallel_profile`. Use the
same BuildBuddy flags, retained history, math thread limits and fixed
Python hash seed zero. A batch contains four complete chains. Compare
every returned document. This tests local scheduling of synthetic
data inside a trusted test process. No external serialized tasks or
process pools enter the application.

Start with seeds 200 through 203 for the first batch and 204 through
303 for 25 more paired batches. Alternate the leading schedule by
batch. Record the first batch separately and include it, pool setup
and shutdown in the primary throughput comparison. Include input and
output transfer in batch wall times. Per-request worker timestamps
stop before return transfer. Input generation, archival and cross-arm
comparison occur outside both clocks. Report warm throughput and
the distribution of batch durations separately. A p99 over 25 batches
is the observed maximum. Use the paired resampling procedure in the
initial results with initial state 420005 for warm throughput ratios.

Measure process CPU on submission and return, add CPU of joined
children upon shutdown and keep both components. Child totals may
include idle pool work. Report the client high-water mark and each
worker's sampled peak. Their sum can double-count pages and omit
unobserved peaks or helpers. Do not equate this with simultaneous RSS.
Withhold a recommendation if setup cancels a warm advantage, resource
consumption is disproportionate, or any result differs. A different
pool strategy cannot supply authorization or stronger isolation.
