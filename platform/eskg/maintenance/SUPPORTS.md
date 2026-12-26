# Incremental support materialization

Local profile for the D3 owner port. A logical influence represents a
member of a justification already supplied by an authorized solver. D3 may
partition these edges by exact consumer and group, but cannot infer a conclusion
or treat competitors and control reads as optional premises.

For admitted manifest E let G(c,g) contain exactly the logical edges in E for
consumer c and group g. Preserve complete influences including occurrence,
input revision and site. Enumerate members by site, then occurrence, then
input. Expose no empty groups. Other kinds stay mandatory in the full index.
The optional owner output SupportGroups materializes this grouping alone.
The host must authenticate every mandatory dependency, verify the supplied
justifications and check authority again before release.

The trusted owner passes Work unchanged to Work<SupportGroups>::repair_groups.
Replacing its public fields violates this profile. A changed group must be
verified in full by the solver before use. Losing a conjunct does not license
a weaker proof.
Rebuild from empty when previous output is absent. Otherwise borrow the
readmitted previous groups. For each dirty consumer, remove each retired
logical member exactly once and insert each new logical member exactly once.
Reject missing removals or duplicate additions. Remove empty groups and
consumers. Share immutable unchanged groups between previous and staged
outputs. Bound all membership edits by both manifests, check cancellation
during iteration and return no partial results. A failed stage leaves the
previous generation unchanged. An owner that accepts a stale or incomplete
manifest violates the port precondition.

For a fixed (consumer, group) the update is
(G_old minus (E_old minus E_new)) union filter(E_new minus E_old).
Prove exact filtered restoration and absence after last-member removal under
complete edge differences. Compare every transition against a fresh exhaustive
grouping over the same inputs, including site changes, duplicate uses,
corrections, complete withdrawals, unchanged alternatives and control-only edits.
Measure both sparse and dense workloads including snapshot validation and
owner verification. Keep refusal limits and report unfavorable comparisons.
