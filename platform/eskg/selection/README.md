# Private integer selection profile

`eskg-native-int-v1` implements one isolated operation under the
[selection contract](../../../docs/science/eskg/ESKG-Selection-Authority.md).
The only public calculation, `select`, consumes a knowledge-contract owner
attempt. It never accepts a readable snapshot as ranking authority.

## Owner boundary

Before the attempt, the trusted host builds the complete authorized selection
roster independently of the proposal. Isolate ingress work, including
malformed optional submissions, from the reader's quotas. Use a selection
partition and cut independent of a wider direct-read universe. An unavailable
mandatory decision or omitted site must refuse the calculation.

Authenticate the exact operation, site payloads, publications, control and
time bindings, deployments, roles, scopes and one-to-one mappings between
GOL identities and ESKG references. A site payload carries authenticated
metadata for a single integer use. Its structural validity alone conveys
no mapping authority. Refuse unknown or lossy bindings, arbitrary graph
exchange, multi-hop port delegation and unverified transformations.
The owner also retains the complete manifest privately. Each returned
influence position resolves to one exact admitted site, including controls
and losing seed proposals. The reserved Run uses the context's tenant,
qualified scope namespace, operation key and immutable manifest revision.
The host must reserve this namespace and prevent conflicting reuse.

The neutral contract checks the exact roster, scalar compatibility, actual
integer bounds, flow, decisions, effective limits and final owner fence.
Every internal error maps to a uniform refusal. Only the private calculation
result may leave that fence. The host must enforce upstream quotas, durable
single-use reservation, live revocation, deadline isolation and fresh checks
for any subsequent effect. A synthetic owner establishes none of these.

## Native calculation

* Enroll a passage only as Candidate. Record accepts a concept, entity,
  event or observation. Evidence vertices require evidence kind. Auxiliary
  controls stay outside the walk. Include at least one membership selector.
  All such inclusion sites require an exact unit value.
* The only edge is a directed mention with a nonnegative u32 weight, exact
  evidence and a single-role ordinal. The only seed is a positive u32 prior
  score. Both use lossless integer conversion to binary64. Each use needs
  an independent approved site. A second graph hop requires its own direct
  endorsement, even if the first is already approved.
* Sort prior scores descending with address ties, cap at 64, then normalize
  reciprocal ranks with offset one. Cold native propagation uses restart
  0.15, empirical tolerance 1e-11 and up to 200 updates. No approximation
  on exhaustion, implicit fallback, warm state, fusion or reranking.
* Reserve 201 residual evaluations and 201 hops, including the final test.
  For n admitted sites charge 32n² + 202n abstract comparison units for
  preparation, ordering, propagation and witness reconstruction. This is
  a profile tariff, not an instruction count. Further bound graph-local
  rows, targets and fan-out independently of GOL slots. For each vertex,
  membership selector, control, auxiliary evidence or prior, debit one row
  and one target occurrence at its exact ESKG reference. For each mention
  debit the source row, its outgoing fan-out and the destination target.
  The shared contract separately accounts for evidence and original roots.
  These counts precede selection, coalescing, normalization and seed caps.
  A candidate with a prior and one incoming mention therefore consumes
  three target occurrences even if the mention has zero weight.
  A cancellation guard checks elapsed time while computing and before
  handing off. Only the host can enforce the cumulative end-to-end budget.

The BuildBuddy target is `//platform/eskg/selection:selection_test`.
Tests use D1 synthetic owner fixtures, the real scalar contract and the
native cold walk. Paired readable histories use a synthetic ingress filter.
No live access policy, public release, cryptographic origin verification,
quantitative coalition bound or host timing guarantee is qualified here.
