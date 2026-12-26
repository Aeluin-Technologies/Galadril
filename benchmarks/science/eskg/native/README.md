# Matched native retrieval worker

This isolated benchmark runs one method on one already admitted and
time-filtered history. The caller must launch a new process per arm,
including a fresh BM25 process if lexical ranks are needed for hybrid
fusion. No request parameter can change the walk configuration. Keep the
[earlier measurements](../README.md) separate. This worker performs no
answer evaluation, parameter selection, model inference or online
authorization.

## Wire

Use the pinned ESKG core and associative rlibs from the same clean checkout.
With those files in the private build directory and REPO pointing at the
checkout, run

```sh
rustc --edition 2024 -O -L . \
  --extern eskg_core=libeskg_core.rlib \
  --extern eskg_associative=libeskg_associative.rlib \
  "$REPO/benchmarks/science/eskg/native/worker.rs" -o matched_native
```

The coordinator launches `matched_native SOURCE GRADER SIBLING ARM` under its isolation
profile with inherited descriptors closed. SOURCE, GRADER and SIBLING are distinct protected files in
the enforced isolation profile. ARM is exactly `bm25`, `seeds` or `walk`. Require LF
termination throughout, no CR or trailing fields.

1. Wait for flushed `DENIED` after all three open attempts return
   PermissionDenied. A missing file fails. This probe cannot establish
   that other aliases, sibling stores, network or service endpoints are
   inaccessible. The supervisor must enforce those restrictions.
2. Write `n d` followed by n ordered units. Each has one nonblank
   normalized UTF-8 line. When d is 1024, each unit also has a line of
   1024 decimal coordinates separated by single spaces, rendered to round
   trip as binary64. Each coordinate line has at most 32,768 bytes.
3. Wait for flushed `SEALED`. All postings, segments and any walk arcs
   have now been built. Only then send one query line and its vector
   line if applicable, then close stdin. The sender enforces this
   ordering independently of the worker's input buffering.
4. Require exit zero and one complete line of space-separated, zero-based
   unit ordinals, possibly empty. Keep the whole order private to the
   coordinator. Pool the first hit per parent session before cutoff.
   Reject all partial output. Never reroute a failure to another method.
   An empty authorized universe is handled outside the worker.

After `DENIED`, a terminal `REFUSED` line can replace either `SEALED` or
the ranking on an input or computation error. Require exit zero and EOF
for this explicit refusal. Record it separately from an empty ranking.
A failed isolation probe or output write exits unsuccessfully and must
invalidate the run. Never infer a refusal from missing output.

## Limits and meaning

At most 128 units with 16,384 Unicode scalars each and 2,048 scalars per
query. Even with four-byte scalars, vector lines and framing this wire
fits 16 MiB. The coordinator enforces additional model token, session,
query-template, elapsed time, memory, CPU and scratch limits. It owns
trusted model identification, exact feature and representation alignment
to every position, annotation exclusion and all admissions. The worker
cannot authenticate supplied vectors. Reject nonfinite vectors or squared
L2 norm more than 1e-5 away from one. Never rescale or silently substitute.

The lexical arm requires d=0. One unused zero coordinate per unit satisfies
the nonempty Index dimension contract. It never enters a similarity or
distance computation. The trained arms require d=1024. The index caps
units plus coordinates plus retained token occurrences at 150,000.
Unicode whole-string lowercasing and splitting on non-alphanumerics retains
runs of 2–64 UTF-8 bytes. D2 BM25 uses k1=1.2 and b=.75 with distinct query
terms and global statistics on this exact universe. Return matches only.

Both trained arms use D2 exact Euclidean distances and lexical hits,
equal channels capped at ten each with reciprocal rank offset one. Only
the walk adds the three largest positive dot products per source,
excluding self, with ascending ordinal ties. No symmetrization or duplicate
collapse. Both arms call D2 recall with restart .15, empirical tolerance
1e-11, 200 updates, 25,000 items and 5,000,000 residual-work units.
Return positive mass only after empirical convergence. Numerical parity
cannot measure retrieval quality.

Synthetic checks in `//benchmarks/science/eskg/native:matched_test` cover
budget boundaries, ordinal ties, Unicode, duplicate vectors, malformed
frames, no-hit lexical behavior and graph influence. A prior single-source local
macOS synthetic smoke check under [worker.sb](../worker.sb) withheld
the query until seal in all three modes. For the three-unit graph fixture
the lexical, seed and walk orders were respectively [0], [0,1,2] and
[1,2,0]. This is a protocol check only. No corpus scores are implied.

The three-probe revision repeated the same two-phase results with the
typed [wire client](wire.py) and three distinct synthetic protected files.
Making any one of the files readable independently caused refusal before
the first acknowledgement. The coordinator must supply three independently
protected paths, validate the LF framing and remove exactly one LF before
calling `ranking`. The client checks data shape without launching processes.
