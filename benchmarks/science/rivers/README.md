# CausalRivers First_release

This package projects the [original archive](https://github.com/CausalRivers/causalrivers/releases/tag/First_release)
for a private coordinator. The source data is attributed to the German
[providers listed by CausalRivers](https://github.com/CausalRivers/causalrivers/tree/a30154fbb9a2e03bae133c643d7e978df63b3766#contributors)
under [Data licence Germany, attribution 2.0](https://www.govdata.de/dl-de/by-2-0).
The release asset ID is 230648753. [The lock](lock.json) records its measured
byte count and SHA-256. GitHub did not supply a digest for this asset.
The only transport changes are column projection, ordering, aliases, a row
index and CSV serialization. Empty cells and the original timestamp strings
survive. Do not assign a timezone or reinterpret measurement units.

## Reproduce the input audit

With a private, read-only copy of product.zip, run from the workspace root.
The binary checks the release hash before opening any member. Store the
output in the private ledger. Units below are the original numeric units.

```sh
bazel run --config=ci //benchmarks/science/rivers:audit -- "$ARCHIVE"
bazel test --config=ci --config=ci-test //benchmarks/science/rivers:rivers_test
PYTHONPATH=benchmarks uv run --no-sync python -m science.rivers.audit "$ARCHIVE" > audit.jsonl
```

Local uv audit SHA-256 was
`066db822bd2c71dc9f74e6569d3a6c31bd8f2151995d7f201654146de0657d32`.
It includes 96, 672 and 3,010 or 8,640 raw-row projections, their CSV digests
and descriptive statistics. This measures the inputs only. There are no
service throughput, tenant separation or predictive performance claims.

## Select and hold out

The selection is `region:family_width:ordinal`. Regions follow the
[official sampling config](https://github.com/CausalRivers/causalrivers/blob/a30154fbb9a2e03bae133c643d7e978df63b3766/config/data_sampling.yaml).
Use `bav` for development, `east` for frozen testing and `flood` for
distribution shift. For local forecast development, use a chronological
validation tail within Bavaria, fit all transforms strictly on earlier data
and purge overlapping horizons. Do not use any test observations or labels
to tune settings. There is no official forecasting split here. Keep the
[upstream discovery protocol](../river_eval/README.md) separate.

Only the coordinator opens a verified archive. The private graph adapter
checks each graph digest before disassembling its numeric adjacency using
pickletools. It never unpickles data, imports globals from the file or
runs upstream sampling code. A separate local comparison against reversed
predecessor entries found exactly the same directed pairs in all three
graphs. The adapter is specific to these files and fails on a digest change.

The [generator](https://github.com/CausalRivers/causalrivers/blob/a30154fbb9a2e03bae133c643d7e978df63b3766/0_generate_datasets.py)
and [sampling functions](https://github.com/CausalRivers/causalrivers/blob/a30154fbb9a2e03bae133c643d7e978df63b3766/tools/graph_sampling_tools.py)
define the selected families. `random` enumerates weakly connected induced
subgraphs. `root_cause` requires a directed path through every node.
`confounder` retains each qualifying branching node and all its successors,
including multiplicity as in the actual upstream implementation. Use
zero-based lexicographic order over sorted node tuples for reproducible
selection. Upstream set iteration can differ. The ordinal alone never
identifies a sample across implementations. The close-distance and random
distractor families are outside this cohort.

| Region | Stations | Edges | random 3 / 5 | root_cause 3 / 5 | confounder 3 / 5 |
| --- | ---: | ---: | ---: | ---: | ---: |
| bav | 494 | 490 | 1008 / 6941 | 488 / 497 | 11 / 159 |
| east | 666 | 651 | 1196 / 7521 | 649 / 655 | 24 / 361 |
| flood | 42 | 42 | 129 / 2139 | 38 / 13 | 1 / 8 |

Send only `observations(source, selection)` to the graph-blind publisher
through its CSV boundary. Alias x0 is the lowest selected station ID and
aliases are local to the selection. Keep the private mapping, corpus and
selection key outside the model job. For a registered geographical trial,
`geography` separately returns raw (X,Y) pairs in alias order. The metadata
description calls X longitude and Y latitude, but observed German X values
around 50 and Y around 13 suggest the opposite. Preserve both axes as
released. Do not derive geodesic distance without resolving this discrepancy.
For private grading, `identities` returns the provider and original station ID.
Use that pair for cross-window entity equivalence. After prediction freeze,
`labels` returns binary adjacency in [effect, cause] order matching the
[official conversion](https://github.com/CausalRivers/causalrivers/blob/a30154fbb9a2e03bae133c643d7e978df63b3766/tools/tools.py).
These labels supply topology only. There is no annotated physical propagation
lag in this release. Estimated delays require separate validation.

## Matched flood audit and counterexamples

All 42 flood stations also occur in East with matching provider IDs and
coordinates. All 129 connected flood triples occur in East. The shift audit
checks station identity, raw coordinates and graph equality for
`east:random_3:68` and `flood:random_3:0`. It compares September 9 at midnight
through October 10 at 08:15 in each year. Missing observations are counted
and excluded from descriptive medians and peaks.

| Year | Missing x0 / x1 / x2 | Median x0 / x1 / x2 | Peak x0 / x1 / x2 |
| --- | --- | --- | --- |
| 2019 | 0 / 2605 / 0 | 0.065 / 97 / 0.194 | 0.53 / 113 / 0.869 |
| 2020 | 0 / 2742 / 0 | 0.046 / 115 / 0.159 | 0.427 / 125 / 1.83 |
| 2021 | 202 / 1915 / 0 | 0.34 / 157 / 0.56 | 0.995 / 208 / 2.6 |
| 2022 | 0 / 4 / 0 | 0.065 / 217 / 0.276 | 0.209 / 334 / 1.46 |
| 2023 | 0 / 0 / 0 | 0.022 / 103 / 0.095 | 0.16 / 183 / 0.377 |
| 2024 flood | 0 / 6 / 0 | 0.53 / 503 / 1.14 | 4.42 / 1710 / 8.83 |

All three 2024 peaks exceed every observed earlier peak for this triple.
Substantial early gaps limit comparisons. This is a descriptive temporal
shift within known stations. It cannot establish a causal effect or
generalization to new basins. The first 8,640 rows of `east:confounder_3:0`
have no x0 or x1 observations. Keep that failure in the denominator of
attempted runs. Filling those channels with zeros would invent signals.
