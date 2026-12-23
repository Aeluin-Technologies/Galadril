# What Registry can predict about information flow

**Design audit.** Registry could identify a write that cannot preserve a
known input restriction before releasing a pipeline. Today the pipeline
definition and its GOL bindings alone do not establish that restriction.
Registry needs a trusted deployment profile and the semantics of the
specific effect. This audit proposes no change to a policy, permission,
runtime decision or publication gate.

## One deployment, two storage profiles

The [scientific pipeline](science/models/authoring.py) routes `samples`
from group `science` through `infer` and `resolve`. The
[encoder](science/models/observer.py) uses the measurement values. When
resolution creates a new identity, [Vision writes the prototype](../platform/vision/src/galadril_vision/connectors/postgres/vector.py)
to `identity_state` for `identity_resolution`. This is a conditional
effect. A pipeline need not create a new prototype for every input.

| Fact | Original deployment | Corrected disposable profile |
| --- | --- | --- |
| Authenticated input in either tenant | Restricted, no compartments | Unchanged |
| Context floor | Public | Unchanged |
| Fresh prototype instance | No prior value receipt | Unchanged |
| Stored target and fields | Public baseline | Restricted module floor, no compartments |
| Prediction for that first write | Cannot retain the input classification | This classification conflict is removed |

The [instrumented runs](OPERATIONS.md#decision-and-cause) located the
original refusal at `write_invariant`, with `WriteDown` on a fresh symbol
in the same active generation. The [compiled-profile test](science/models/publication_test.rs)
also isolates the predicate with a constant user ceiling. The
[fixture](../tests/e2e/environment.py) derives a distinct authority revision
for `science.machine` and `science.river`. The
[configuration tests](../tests/e2e/test_support.py) compare both profiles
and preserve the original as a negative control. The
[negative control](https://app.buildbuddy.io/invocation/5089fd3e-d669-478c-9833-b85ffa1dc433)
matched four expected refusals. The
[corrected-profile run](https://app.buildbuddy.io/invocation/18f2835a-1fc4-41c4-ab70-25bdda4ce873)
completed one inference and one resolution, then failed at the sink.
This run does not qualify Ray or establish a completed graph write.
See the [operational record](OPERATIONS.md) for execution evidence.

## A separate check for the worker JSON contract

The [measurement declaration](science/models/measurements.gol) assigns
`sample_index` the logical type `u64`. The [Gateway worker profile](../services/gateway/src/application/usecases/gol/host.rs)
selects `IntegerEncoding::DecimalStrings`. The
[GOL scalar exporter](../platform/ontology/rust/src/export/scalar.rs)
therefore requires a decimal string even when the value fits in a JSON
number. A numeric index of `8` in the input must become `"8"` in the GOL
proposal. The [inference adapter](../platform/vision/src/galadril_vision/adapters/builtin.py)
copies the observer's `gol_event_value` into the record. The
[sink](../platform/vision/src/galadril_vision/compute/tasks.py) uses the event
value as a write proposal. A number reaching that boundary conflicts with
the wire contract regardless of its IFC label. The failed stage alone
cannot identify the rejected field.

Registry could compare a reviewed, versioned worker output schema and its
field mapping with the exact GOL wire representation for the selected
handler. The DAG's model name, artifact path and selectors do not describe
the nested JSON produced at runtime. Shape coverage must include derived
edges, state and embeddings as well as model output. A fixture test should
submit both representations to the real schema validator with identical
authority and values, then check the authenticated stored representation.
Keep integer bounds, nullability, business invariants and runtime proposal
validation intact. A schema mismatch and a forbidden write need distinct
diagnostics.

## What is available, and when

| Registry boundary | Evidence and limits |
| --- | --- |
| [GOL validation and publication](../platform/registry/src/application/gol/service.rs) | The compiler builds a security contract under [the host authority](../platform/registry/src/domain/gol.rs). It checks the source-authoring ceiling. A valid Public type can be appropriate for a different source. This step lacks the consuming pipeline path. |
| [Draft and binding](../platform/registry/src/application/authoring.rs) | A draft may be incomplete. Binding captures a tenant-local generation, source revision and candidate symbols. Approval checks executability and compiles the draft composition. An early diagnostic must tolerate unresolved bindings. |
| [Release validation](../platform/registry/src/application/registry.rs) | `validate_pipeline_bindings` checks graph structure, ingestion bindings, capabilities and selected model or partition selectors. Release additionally checks bound generations and published resource resolvers. The [ingestion projection](../platform/registry/src/domain/ingestion/publication.rs) identifies the group, source and direct consumer. A legacy group can be empty. |
| [Composition and deployment](../platform/registry/src/application/registry.rs) | `compile_composition` expands pinned child revisions. Managed publish checks approval and release bindings. Deploy recompiles the pinned release via `compile_pipeline_revision`. The separate `publish_pipeline` path also validates and compiles unmanaged pipelines. |

For a future check, resolve the exact archive while checking
[active bindings](../platform/registry/src/application/gol/bindings.rs).
Use its verified provenance, generation and
[private route requirements](../platform/ontology/rust/src/archive/remote/snapshot.rs).
The [descriptors](../platform/ontology/rust/src/authorization/contract.rs)
expose data flows, control flows and dependencies. Keep them inside
Registry. Evaluate paths **after composition** so a parent source reaching
a child write is visible. Preserve the mapping to the child's own block,
revision and generation. Apply the same analysis to both publication paths
and recheck deployment inputs before activating a release.

## Missing evidence and a conservative check

1. **Bind the deployment.** The [Compose services](../tests/e2e/environment/compose.yaml)
   share `GOL_AUTHORITY_CONFIG_PATH`. Gateway alone receives
   `GOL_RUNTIME_CONFIG_PATH`, including the context and tenant/group
   ingress floors. A trusted operator would need to supply a versioned
   projection of those floors to Registry. A group name, author preference
   or connector declaration cannot vouch for a floor. A changed deployment
   profile invalidates a previous assessment.
2. **Bind the effect.** Resolve the state selector against the exact
   publication. The [Vision block contract](../platform/vision/src/galadril_vision/application/ontology.py)
   identifies the target. It does not specify every read, condition,
   destination or purpose implemented by a handler. Require reviewed
   semantics for the pinned capability and distinguish fresh writes from
   updates. Neither all candidate symbols nor every reachable branch is
   necessarily observed.
3. **Compute a lower bound per path.** Join only unavoidable inputs,
   context and mandatory control dependencies. Follow authenticated
   handoffs. Preserve alternatives across mutually exclusive branches.
   Use [GOL flow ordering](../platform/ontology/rust/src/authorization/flow.rs),
   including compartments and destination and purpose restrictions.
   Never substitute maximum clearance for the current label.
4. **Compare at the actual write.** For a fresh proposal without an
   instance floor, the stored descriptor must dominate the lower bound.
   Check the root and required fields. An incompatible sink or forbidden
   purpose is a distinct constraint. For existing values the
   [runtime decision](../platform/ontology/rust/src/authorization/decision.rs)
   can join authenticated instance evidence into the effective target.
   Without that evidence, avoid predicting a definite mismatch from the
   descriptor alone.

Report a proven conflict for the affected effect and path. Rejecting an
entire release would require proof that a required behavior cannot succeed.
For optional paths, report the condition. For incomplete evidence, report
unknown. A passing comparison means only that this check found no conflict.
Keep existing failures for missing required bindings and unavailable
archives. Give authorized authors bounded reasons and scoped block
references without exposing private descriptors, receipts or identities.

## Verification and runtime obligations

Extend the [publication tests](science/models/publication_test.rs) with the
actual derived authority and both tenant profiles. Hold clearance constant.
Vary only the trusted ingress, then only the target floor. Exercise a
restricted field under a public root, missing compartments, a forbidden
purpose, a high control dependency and an unrelated high branch. Test a
child pipeline receiving a parent input, stale authority or generation
pins, an unknown handler, and an update requiring an unseen receipt.
Check that a draft remains editable and that both release paths agree.

Even after a compatible prediction, [Gateway](../services/gateway/src/application/usecases/gol/host.rs)
must authenticate the source, verify lineage and value receipts, resolve
current and pinned contracts, check live SpiceDB and Cedar decisions,
account for actual candidate reads and observable outcomes, and enforce
permits through the effect boundary. A revocation after publication must
still stop the operation. Static analysis cannot issue a permit or a
receipt.
