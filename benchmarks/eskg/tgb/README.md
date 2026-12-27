# TGB 2.0 chronology and replay controls

The [TGB 2.0 authors](https://proceedings.neurips.cc/paper_files/paper/2024/hash/fda026cf2423a01fcbcf1e1e43ee9a50-Abstract.html)
publish [tkgl-polecat](https://tgb.complexdatalab.com/docs/tkg/) (CC0 1.0,
derived from POLECAT) and [thgl-github](https://tgb.complexdatalab.com/docs/thg/)
([CC BY 4.0](https://creativecommons.org/licenses/by/4.0/), derived from GH
Archive). This adaptation uses the original observations for storage and
replay. It omits generated inverses and evaluation negatives from fact
counts, adds isolated simulated revisions and exports no endpoint identifiers.
It produces no link-prediction score.

## Journal cross-check

The temporal targets also pipe the complete authenticated event spool into
[the Rust adapter](journal.rs) on the same isolated worker. The adapter
records every occurrence as a private ESKG observation. Preserve original
ordinals and duplicates. Convert valid instants from Unix seconds to
microseconds. The observation clock is unavailable in this release.
Publication and recording use separate simulated ticks. Each group of
4,096 ordinals has an independent domain and journal, dropped only after
the four possible edit batches and five historical reads. No simultaneous
17M-row in-memory graph or cross-partition publication is measured.

The first occurrence of each of the 256 selected sources gets a second
occurrence, a retirement, a new line restoring the external event and a
retrospective time correction. Permanent tombstones never resurrect.
The [source check](journal.py) compares every visible occurrence of the
1,024 selected keys at five cuts against a second CSV pass, including the
original time, occurrence ID, endpoints and relation. The immutable spool
owns the endpoint and relation payload. This checks structural history.
It does not establish GOL admission or a privilege to disclose that data.
Journal time includes streaming and output. The other projection's timing
ends before the journal begins. The small test covers cross-partition
duplicates, malformed ordinals and truncated input.

## Remote procedure

Use the repository's authorized BuildBuddy setup. Keep the Git SHA, GOL pin,
worker image and CPU, memory, storage, I/O and invocation metadata with each
result. All payloads stay in disposable worker scratch space.

```sh
bazel test --config=ci --nocache_test_results --spawn_strategy=remote \
  --strategy=TestRunner=remote --noremote_local_fallback \
  //benchmarks/eskg/tgb:source_test //benchmarks/eskg/tgb:replay_test \
  //benchmarks/eskg/tgb:revisions_test
bazel test --config=ci --nocache_test_results --spawn_strategy=remote \
  --strategy=TestRunner=remote --noremote_local_fallback --test_output=all \
  //benchmarks/eskg/tgb:polecat_inventory //benchmarks/eskg/tgb:github_inventory
bazel test --config=ci --nocache_test_results --spawn_strategy=remote \
  --strategy=TestRunner=remote --noremote_local_fallback --test_output=all \
  //benchmarks/eskg/tgb:polecat_replay //benchmarks/eskg/tgb:github_replay
```

Inventory uses only the [locked version-one file registry](https://github.com/shenyangHuang/TGB/blob/c41fde52ff814eb9f1b462759f67af729d27bdf7/tgb/utils/info.py)
for release 2.0.0. A first capture establishes an observed size and SHA-256,
without authenticating a publisher signature. Replay requires the separately
recorded exact size and digest in `run.py`. Never auto-accept changed archives.
The [initial BuildBuddy inventory](https://app.buildbuddy.io/invocation/bc3e843c-0b65-4487-a908-58e284ba506d)
recorded 15,451,151 bytes for POLECAT and 589,665,629 bytes for GitHub.
It also established the exact event and node-type headers checked on replay.
The compressed limit is 10 GiB. Walk at most 128 entries with a declared
aggregate expansion of at most 40 GiB. Read each ordinary member to EOF
for CRC validation, without extraction or deserialization of pickled data.

## Oracle and interpretation

Follow the [numeric columns](https://github.com/shenyangHuang/TGB/blob/c41fde52ff814eb9f1b462759f67af729d27bdf7/tgb/utils/pre_process.py)
and [loader masks](https://github.com/shenyangHuang/TGB/blob/c41fde52ff814eb9f1b462759f67af729d27bdf7/tgb/linkproppred/dataset.py#L358-L437).
Keep original integer time values and source precision. POLECAT has daily
resolution. No mapping to recording or availability time is implied. Fail
on time regression. Store each original row as five unsigned 64-bit
big-endian integers in the order timestamp, one-based ordinal, source,
destination, relation. The worker holds only the distinct endpoint set
and bounded counters in memory. GitHub node types must cover every endpoint
exactly once. Their authoritative IDs remain in the pinned node-type file.

Compute the 70th and 85th percentiles over the loader population. Each
POLECAT occurrence contributes two equal timestamps for this calculation.
The inverse is uniquely associated with the original ordinal. An order
statistic at zero-based index i therefore uses original row floor(i/2).
GitHub uses each row once. Use rational linear interpolation then floor
for inclusive integer thresholds. Find the last row at or below each cut
by binary search. Equality always stays in the earlier split.

Close and reopen the staged projection. Independently parse source records
and reserialize every field by ordinal. Exact byte equality per occurrence
implies equal per-relation bags by induction at every timestamp boundary,
including repeated tuples. Compare full and first-source outgoing prefix
digests at split ends. Classify each row independently against the two cuts,
then check all split and relation counts. The synthetic overlay retains the
first occurrence and exercises withdrawal, reinsert and a correction to an
earlier valid point under separate simulated clocks.

The report separates projection and verification wall and CPU durations.
Both exclude acquisition and ZIP verification. Peak RSS covers the process.
The 10-million-row endpoint count checks suitability of the GitHub prefix
for the separate capacity trial. Reopening a scratch file does not establish
crash durability, temporal database latency, production authorization,
a capacity result or ESKG engine parity.
