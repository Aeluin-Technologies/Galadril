# Madrid public baseline

[Powered by CRTM](https://www.crtm.es/). Historical, derived transport data.
Preserve the [CRTM terms](https://www.crtm.es/licencia-de-uso/), original
dates and notices. No endorsement or current timetable is implied.

This harness prepares the [frozen study](../../../docs/src/architecture/eskg-research/benchmarks.md).
It inventories [Chaves-Fraga et al., GTFS-Madrid-Bench](https://github.com/oeg-upm/gtfs-bench/tree/f391cf3d3594eb1671ae6f85e619036cdab3915c)
(Apache-2.0 code). The 43 records in `source.tsv` are Git object names,
byte sizes and paths from the [pinned public tree](https://api.github.com/repos/oeg-upm/gtfs-bench/git/trees/f391cf3d3594eb1671ae6f85e619036cdab3915c?recursive=1).
They include the SQL seed, composer and header metadata, schema files,
mapping set, 12 simple and 18 complex queries. No script, jar or SQL
statement from that archive runs. The tests read explicit named members
only. A changed or missing Git object fails acquisition.

## Execution

Use BuildBuddy Linux x86-64 on a recorded clean revision. Keep both
external-data targets on the disposable Firecracker image pinned in
`../worker.bzl`. The external network is needed for public GitHub and PyPI
assets. Do not mount operator secrets, private fixtures or working copies in
these actions. Keep invocation, action IDs, actual CPU, memory, I/O, image
and output records under the study's evidence policy.

```sh
bazel test --config=ci --config=release --config=ci-benchmark \
  --nocache_test_results --spawn_strategy=remote --strategy=TestRunner=remote \
  --noremote_local_fallback --test_output=all \
  //benchmarks/eskg/gtfs:source_test //benchmarks/eskg/gtfs:scenarios_test \
  //benchmarks/eskg/gtfs:materialize_test //benchmarks/eskg/gtfs:successor_test \
  //benchmarks/eskg/gtfs:inventory \
  //benchmarks/eskg/gtfs:madrid
```

`inventory` reports the archive SHA-256, verified object count, query
roster size, planned matrix size and native wheel identity. `madrid` uses
[PyOxigraph 0.5.14](https://pypi.org/project/pyoxigraph/0.5.14/) from
[Oxigraph](https://github.com/oxigraph/oxigraph/tree/v0.5.14), available
under MIT or Apache-2.0. It accepts a single CPython 3.13 GNU/Linux x86-64
wheel with the exact PyPI URL, size and SHA-256 pinned in `inventory.py`.
Only the checked native extension is loaded in the isolated action.
No installation, dependency resolution, entry points or upstream Python
startup hooks are needed. Keep upstream notices in any authorized redistribution.

## Interpretation

* The SQL seed predates VIG expansion and generator cleaning. This is a
  separate raw input baseline. It cannot certify generated GTFS-1, 10 or
  100, source adapter interchangeability or an ESKG implementation.
* Apply the frozen CSV RML templates to the raw named columns. Retain SQL
  nulls separately from lexical values. An equality join can yield multiple
  distinct parent subjects. The 85 predicate-object maps produce 86 rules
  because the trip service predicate has two parent mappings.
  Collapse repeated child subject and join keys per rule before expanding
  parent subjects. This retains RDF set semantics for the 58,540 SHAPES
  records. It cannot certify occurrence-level lineage or duplicate counts.
  Oxigraph reads the Turtle mapping and evaluates
  SPARQL on the emitted RDF. This closed projection needs independent
  validation against RMLMapper and Jena before becoming an answer oracle.
* Read the root query templates directly, including q12 in the simple
  directory. Parameter choices belong to this study. Use the first lexical
  agency and route keys, one day after the earliest calendar start, 40.4
  for both latitude thresholds, the pattern `a` and 1900–2100 as date
  bounds. Retain actual bound query digests, variable order, binding counts,
  bag and ordered digests, first answer time and elapsed enumeration time.
  Bag commitments preserve unbound columns and duplicates. Absolute order
  may vary within ties. No observed process timing is an acceptance score.
  Per-phase process counters report cumulative user and system CPU time,
  Linux peak RSS, block operations and scratch capacity. These include
  preparation and cannot stand in for per-query attribution.
* `matrix()` enumerates 2,520 intended cells over three scales, ten
  distributions, seven rates, four operations and three feed contracts.
  The executable change control projects the route key, service key and
  Monday bit, and trip/route/service binding. It tests snapshot detection,
  signed row application and partial upserts followed by a complete
  checkpoint. Ranking uses the length-prefixed UTF-8 seed `eskg-study-v1`,
  population, operation and key. Zero-based residues 0, 1, 2 clone, edit and
  delete respectively. A shared edited calendar splits only once when an
  unedited trip still references it. A mixed cohort smaller than three is
  labelled degenerate. The successor expansion follows stop times, frequencies,
  calendar exceptions, shapes and parent stations. This source-level control
  cannot establish full successor materialization. Upstream positive-rate
  selection overshoots by one on integral products. At 100% its distinct
  selection loops for delete and modify cannot terminate. Preserve that
  upstream limitation separately from the deterministic extension.
