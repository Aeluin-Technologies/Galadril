# Does the last state erase a candidate seen before an alarm?

One retrospective attribution and correction, locked after [the support
audit](OPPORTUNITY_RESULTS.md). The validation and test panels of 14
hardware-in-the-loop incidents each have already been exposed. Keep the
[existing splits, labels, provider pins and score](TRIAGE.md) unchanged.
Do not use the training runs to change the decision or reopen any other
population. No fitting, significance claim or deployment decision.

## Question and admissible information

The official [TimeRank worker](https://github.com/causalgraph/causRCA/blob/d932ab7ad91abe889b67e4d87186d0fccec7fbc1/src/causrca/rca_models/unsupervised_rca_models.py#L66-L108)
uses the [last state](https://github.com/causalgraph/causRCA/blob/d932ab7ad91abe889b67e4d87186d0fccec7fbc1/src/causrca/rca_models/common.py#L33-L36)
at the supplied prefix. Let L be the greatest publication time of any
alarm, including a reset. Its unfiltered ranking A should contain exactly
the non-alarm channels whose **last** publication is strictly before L,
or all observed non-alarm channels if no alarm exists. A non-alarm with
first publication before L and last publication at or after L has a
strict predecessor that this projection masks.

Before any graph access, check this support identity. Trigger a second
view only for such a gap, removing non-alarm rows at or after L, keeping
every alarm and every earlier row byte for byte. Otherwise replay the
unchanged prefix as a matched computation control. The official autonomous
worker must now return exactly the union of A and the masked channels.
These are timestamp constraints on publications. They neither identify
an onset nor demonstrate a physical cause. Never count either view as
independent evidence. Fail on any input, binding or support mismatch.

Primary diagnostic on test is **the number of originally missing manipulated
channels recovered by this rule**, with their tied versus later last-update
counts. Count also previously unseen, alarm, and no-strict-predecessor
omissions. Report how many extra non-target channels the expansion admits,
whether all manipulated channels are represented, the number of cases
triggering the new view and the number of old order changes by the worker.

## Locked ranking comparison

The original answer is immutable. Use the second worker's positions for
the recovered channels. Fill all other slots from A in order. This unique
insertion preserves every comparison within A. Compare with appending the
same extra channels in second-worker order after A. Appending cannot reduce
AP@3, though it can lengthen the list and lower candidate precision.
Keep the unmodified second worker as a control for changes to existing
ties. Apply [the original G](TRIAGE.md) separately to all four rankings
using the identical active alarms and authorized graph. Require flat and
Rust journal parity. P remains the historical official expert comparator.
No selection based on observed scores.

Primary ranking comparison is test MAP@3 of **G after stable insertion
minus G on A**, all 14 cases with one graph-informed review each. Report
also the change without G, their difference as a paired interaction, the
append and worker controls, and corresponding validation figures. Measure
first-lead and complete-set recovery, corrections, regressions, AP moves,
withdrawals, and list sizes by split and subsystem. Scores are deterministic.
No confidence scores or simulated readings. Do not mix with the previous
seven-review comparison. A complete candidate list does not guarantee a
better ranking, and a graph parent is still only a candidate.

Each arm has the same two autonomous worker responses on the same initial
information. The second call is materialized even when unnecessary. Compare
within level of graph access. Offline evaluation materializes all paired
alternatives and does not measure a production speedup. Restrict both
views to one authorized snapshot. Revoke them together if the contributing
prefix or permissions change. This is a private benchmark, without any live
service registration. Release aggregate metrics and commitments only.
