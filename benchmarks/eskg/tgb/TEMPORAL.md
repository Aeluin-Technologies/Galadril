# Historical TGB query and maintenance control

Use the [original TGB replay procedure, attribution and dataset pins](README.md).
The [TGB 2.0](https://proceedings.neurips.cc/paper_files/paper/2024/hash/fda026cf2423a01fcbcf1e1e43ee9a50-Abstract.html)
inputs are [tkgl-polecat](https://tgb.complexdatalab.com/docs/tkg/) (CC0 1.0)
and [thgl-github](https://tgb.complexdatalab.com/docs/thg/) (GH Archive,
[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)). The control adds
an outgoing index and simulated updates on disposable workers. No source
identifiers leave scratch space. There is no prediction task.

Run on the repository's authorized Linux BuildBuddy workers. Retain the
invocation, revision, worker image and resource metadata with each result.

```sh
bazel test --config=ci --nocache_test_results --spawn_strategy=remote \
  --strategy=TestRunner=remote --noremote_local_fallback --test_output=all \
  //benchmarks/eskg/tgb:temporal_test //benchmarks/eskg/tgb:github_temporal \
  //benchmarks/eskg/tgb:polecat_temporal
```

## Input and reference checks

The chronological replay checks every original occurrence against its raw
CSV row, including duplicate facts and ties. It excludes generated inverse
edges and negatives. Exact ordered equality implies equal relation bags at
every timestamp prefix. A further pass compares cumulative relation counts
at the three split endpoints and reconstructs complete selected outgoing
neighborhoods directly from CSV. Each run requires the following disjoint
split counts from the pinned source replay.

| Dataset | Train | Validation | Test |
| --- | ---: | ---: | ---: |
| tkgl-polecat | 1,246,556 | 266,736 | 266,318 |
| thgl-github | 12,249,711 | 2,624,934 | 2,624,932 |

An immutable, memory-mapped spool stores 40 bytes per occurrence. A stable
sort writes one 32-bit offset per occurrence. On open, the worker verifies
exact length, bounds and strict source/offset ordering, then retains the
source column for binary search. Index construction is capped at 20 million
rows. All original rows participate in replay and indexing.

Select 256 evenly spaced mixed-relation sources by sorted ID, include the
busiest source and fill to 1,024 with equally spaced remaining sources.
Exceeding one million original occurrences across these keys fails the run.
This deterministic sample emphasizes mixed neighborhoods and includes a
hub. It does not estimate a traffic-weighted distribution.

## Maintenance and historical reads

The entire original dataset becomes visible at synthetic availability tick
5. A single writer appends four synchronous SQLite transactions of 256
changes, one per mixed source. Original CSV row ordinals distinguish
identical tuples. Each change targets the first occurrence of that source
unless the action issues a new ordinal.

| Availability | Observation | Recording | Action |
| ---: | ---: | ---: | --- |
| 8 | 6 | 7 | Insert an identical tuple with a fresh ordinal |
| 12 | 10 | 11 | Withdraw the original |
| 16 | 14 | 15 | Restore the original |
| 20 | 1 | 19 | Correct the original valid instant to one integer unit earlier |

Only source valid times are real. The offset tests an adjacent boundary
and has no calendar interpretation, including for daily POLECAT. Observation
and recording are synthetic log metadata. Reads select the latest available
version per ordinal before applying inclusive valid-time predicates.

For every key at each availability cut, materialize six ordered answers.
Three are cumulative chronological split prefixes. Two are point lookups at
the original first instant and the adjacent earlier instant. The last is a
union of the lowest and highest relation IDs, using an absent second ID for
single-relation sources. A reference function applies the edit schedule
directly to the CSV-derived lists without consulting the index or revision
log. All rows must match, in order, at publication and again after reopening
the spool, index and database with the entire revision history present.
This yields 61,440 checked answers per dataset.

## Interpreting measurements

Each phase and cut reports nearest-rank p50, p95 and p99 wall nanoseconds
over 1,024 complete materializations per query class. The timer includes
revision selection, posting lookup, filtering and ordering. It excludes
probe creation and oracle checks. Numeric samples are in the undeclared
test outputs. Query-phase process CPU includes verification. The four
individual commit times include batch checks and synchronous commit with
an open connection. Ingest includes archive inspection, capture and index
construction. Total wall and process CPU exclude download and include replay
and verification. Peak RSS is process-wide in Linux KiB. Retained file
sizes exclude the archive and in-memory structures.

Reopening exercises same-process historical reproducibility with an
uncontrolled filesystem cache. These measurements characterize this private
NumPy and SQLite control only. ESKG authorization, PostgreSQL latency,
multi-writer consistency and crash recovery require separate evidence.
