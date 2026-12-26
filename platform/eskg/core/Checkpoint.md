# Structural line checkpoint profile

The existing Gateway receipt tracks 1–16 physical rows of a live instance
with the same selector and anchor. Its signed proof, obligations, and
current authorization remain the owner's responsibility. No GOL receipt,
new trust root or compaction is introduced. Generic ESKG commits may
interleave lines, so commit distances cannot stand in for row counts.

Use one private structural checkpoint index per History, keyed by complete
Stable, storing the verified prefix length. At genesis no anchor exists.
The complete immutable history and issuance set stay resident. No external
index import, restoration, revocation exception or earlier cut deletion.
Checkpoint state never changes the selected head or admitted transcript.

A structural replay through a closed cut requires the exact expected head,
including tombstones. Resolve the last line position at that cut first.
The first window starts at genesis. Later windows reinclude the previous
verified head and therefore add at most 15 revisions. Reject missing heads,
foreign lines, future cuts, gaps, non-increasing commits and revision 17
without prior verification. Replay checks full stable identity, exact
predecessors and commit order against retained immutable rows. A checkpoint
may advance only at a complete 16-row window, after checking every row.
An earlier complete window may be verified after later commits. Earlier
history remains accessible through ordinary head selection. Do not silently
move a checkpoint backward. Verify old windows using the original prefix
or reject a request behind the recorded anchor.

An independent custody accessor always requires a live head and a complete
genesis interval of at most 16 rows, even after structural checkpointing.
No suffix alone can certify a GOL proof. Host publication still requires
authenticated ledger material, external evidence, live authority and a
fence. The structural API is only for a trusted history owner.

Tests compare all cuts to an independent replay with interleaved lines,
wrong heads, tombstones and boundary lengths. Prove scalar window coverage,
strict progress, overlap and the independent custody cap with Verus.
Assume exclusive access and immutable retained vectors built by History.

Review decision. Bind the latest anchor to prefix length, exact head Ref and
its immutable commit. Require replay to cross-check the anchor against the
retained vector. Reject structural replay behind the latest anchor and
nonprogressing checkpoint publication. The independent bounded prefix is
only for the current live head. It is not a Gateway validation result.
Advance at lengths 16, 31, 46 and so on. Validate cuts 15–17 and 30–32
with unrelated commits interleaved. The trusted owner cannot replace the
history beneath an anchor, and failed verification leaves the index intact.
