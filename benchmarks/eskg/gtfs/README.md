# Madrid public baseline

[Powered by CRTM](https://www.crtm.es/). Historical, derived transport data.
Preserve the [CRTM terms](https://www.crtm.es/licencia-de-uso/), original
dates and notices. No endorsement or current timetable is implied.

This harness prepares the [frozen study](../../../docs/src/architecture/eskg-research/benchmarks.md).
It inventories [Chaves-Fraga et al., GTFS-Madrid-Bench](https://github.com/oeg-upm/gtfs-bench/tree/f391cf3d3594eb1671ae6f85e619036cdab3915c)
(Apache-2.0 code). The 43 records in `source.tsv` are Git object names,
byte sizes and paths from the [pinned public tree](https://api.github.com/repos/oeg-upm/gtfs-bench/git/trees/f391cf3d3594eb1671ae6f85e619036cdab3915c?recursive=1).
They include the SQL seed, composer and header metadata, schema files,
mapping set, 12 simple and 18 complex queries. For the raw input targets, no script, jar or SQL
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

## Publisher generation and successor replay

Use the same remote-only flags above, with explicit targets. Start with
`//benchmarks/eskg/gtfs:generated_test`, `:control_test` and `:generate_1`.
Run `:generate_10` and `:generate_100` separately. The inventory targets
check the ten CSV members and count rows without accumulating the whole
scale in memory. They do not measure SPARQL.

The [publisher's Docker repository](https://hub.docker.com/r/oegdataintegration/gtfs-bench)
and [GitHub generator](https://github.com/oeg-upm/gtfs-bench/blob/f391cf3d3594eb1671ae6f85e619036cdab3915c/generation/generate.sh)
are separate trust inputs. The pinned amd64 image digest is
`sha256:f7b93f4491de1dfc58d4d86d1bbf61137046aea3a2e2b78c098fed35e6d8b460`.
The worker pulls this immutable image. Inside a network-disabled container
with no host mounts, verify the embedded commit and clean generator tree,
start the image's seeded MySQL service, run VIG 1.8.1 with the selected
scale, then run the official cleanup and header scripts. The wrapper
checks failures at each step and bypasses the interactive composer.
These steps use the image's original dependencies. The container does
not receive credentials or the private repository. Digest checks ensure
artifact identity but do not prove upstream publisher signatures.
Keep generated files in disposable worker scratch. Compare each CSV hash
before comparing runs, since the VIG scale is not a content identity.

Run `:raw_replay` for the unscaled seed and `:scale_1_replay` for the
generated scale-1 CSV when its generation checks pass. The latter runs
the generator within the same action. It interprets empty CSV fields
as absent, preserving row multiplicity. Fail on missing keys or invalid
references. The existing `:madrid` action remains the original raw
baseline with its own emission order.

For each replay, freeze parameters on the original input, evaluate the
base and 28 single-step successors and run 30 SELECTs per graph. Repeated
zero-change cases and edits that round down stay in the report. Each
case produces a JSON Lines file in the test's undeclared outputs with
query identities, variable names, binding commitments, counts and times.
The summary logs the number of reconstructed and retained map outputs.
The three delivery modes are verified on the change projection. The
full RDF rebuild happens once per successor, never counted three times.

The reference path re-evaluates all 86 object rules against complete
source rows and loads a new graph in Oxigraph. A second implementation
uses in-memory SQLite equality joins and separate term rendering for the
initial population and every rule whose source or parent table changed.
It reuses immutable commitments from the original baseline for all other
rules. Compare the number and SHA-256 of sorted distinct N-Triples per
rule before any query. This detects dirty-map omissions, join and output
differences under the shared parsed mapping. It cannot test the shared
mapping parser, independent SPARQL semantics, engine integration or
durable incremental performance. The source change generator and
independent control do not alter any Galadril production path.

## Scale 10 and scale 100

Run `:scale_10_base` first, then the independent `:scale_10_create`,
`:scale_10_modify`, `:scale_10_delete` and `:scale_10_mixed` shards.
Each operation regenerates and checks the same base before its seven
successors. Count the repeated bases only as reproducibility checks.
All ten CSV hashes per scale are fixed in `generated.py`. Each replay
at this scale requires at least 8 GiB of free scratch. It bulk loads
each graph into a fresh on-disk Oxigraph store and spills sorted answer
runs at 32 MiB of serialized bindings, up to 256 runs. The merge retains
duplicate rows and the in-memory digest convention. The source rows and
distinct triples for one mapping rule still use memory.

The separate `:scale_10_memory` calibration requests six compute units
and bulk-loads into an in-memory Oxigraph store while retaining the same
bounded external sort. Compare result commitments with the disk control.
Keep storage modes and resource classes explicit in performance reports.

Run `:formats_test`, then `:scale_100_sql` and `:scale_100_mixed` as
separate remote actions. Both regenerate all ten CSVs, verify the scale-100
content hashes in the container and run the [publisher's MySQL loader](https://github.com/oeg-upm/gtfs-bench/blob/f391cf3d3594eb1671ae6f85e619036cdab3915c/utils/mysql5.sql).
The script's hard-coded directory `/data/datasets/sql/1` and database
`gtfs1` contain only verified scale-100 files and their import. Require
all ten row counts and a grouped count of stop visits for each route
through TRIPS and STOPS to match a separate CSV computation. This does
not verify SQL coercions outside these keys, including decimal and date
conversion or exception-type normalization.

The mixed action tests the four-table projection of rotation offset 4.
Use ROUTES from MySQL, TRIPS from XML, STOPS from CSV and STOP_TIMES from
JSON. Run the [composer converters](https://github.com/oeg-upm/gtfs-bench/blob/f391cf3d3594eb1671ae6f85e619036cdab3915c/composer/app.py#L455-L476)
in the same pinned image. To bound parser memory the JSON source is
split before conversion into 20,000-line parts with repeated headers.
This requires single-line STOP_TIMES rows in the frozen input. No payload
is extracted into the working tree. Verify parent keys and grouped counts.
This is a base transport comparison only. It does not cover the other
six tables in the rotation, MongoDB, complete field equivalence, all
format profiles, scale-100 RDF generation, edits or SPARQL.

## Converted input materialization

At scales 1 and 10, run `:distribution_test` first and request each
profile explicitly. For example, on a remote Bash client use the same
remote-only flags with these targets.

```sh
//benchmarks/eskg/gtfs:scale_{1,10}_{json,xml,sql,rotation_0,rotation_1,rotation_2,rotation_3,rotation_4}
```

These actions build the complete base graph only. Every action generates
ten CSV files and checks them against the frozen hashes. In the disposable
publisher image, run `csv2all` for JSON arrays and `di-csv2xml` for
`Category/Record` documents in 20,000-line parts. Use the same fixed
MySQL import path described above for SQL sources. Select all columns
of each required table from the local service. Read batch-mode escaped
text with its header and interpret the MySQL client sentinel `NULL` as
absent. This is specific to the locked fixture and cannot distinguish a
literal string of that spelling. Record each converted artifact's digest.
For file conversions require the same row order and values as CSV,
treating empty fields as absent. Preserve the actual SQL values after
import, including date and decimal lexical changes. SQL comparisons
require cardinality and independent mapping checks but do not assume
CSV-equivalent answers.

Read the matching pinned `gtfs-{csv,json,xml,rdb}.rml.ttl` rules for
each source, combining by table within a rotation. The SQL source
projection recognizes the publisher's `SELECT * FROM TABLE` forms.
Neither mapping text nor credentials in the mapping configure a network
connection. Both renderers must agree on each rule before the same
30 SELECTs execute. Preserve the graph and result commitments for
cross-profile comparisons. A successful execution alone does not
establish cross-profile equality.

Each `rotation_N` uses the table order and offset in `profiles()`. For
the two MongoDB slots it reads the composer's JSON transport with the JSON
mapping. These auxiliary four-format rotations do not implement xR2RML,
live MongoDB joins or the complete five-format cells of the study.

## Networkless MongoDB input

Run `:mongo_test`, then `:scale_1_mongo` and `:scale_1_live_4`. The
`:scale_{1,10}_mongo` actions read all tables from MongoDB. The
`:scale_{1,10}_live_{0,1,2,3,4}` actions use the five original source
assignments with two live MongoDB tables per rotation. Keep them separate
from the `rotation_N` file controls.

Use the historical [Docker Official Image for mongo 3.6.7](https://hub.docker.com/v2/repositories/library/mongo/tags/3.6.7)
for Linux amd64, digest
`sha256:4ec86590eb438d37ab62fb09fffd7de4b98b4c78a80aafb2e7838c15e3b871ba`.
This unmodified [AGPLv3 release](https://github.com/mongodb/mongo/blob/r3.6.7/GNU-AGPL-3.0.txt)
predates the [October 2018 change](https://investors.mongodb.com/news-releases/news-release-details/mongodb-issues-new-server-side-public-license-mongodb-community).
It is obsolete. Use only in a disposable, isolated test worker with the
public fixture. The second container disables external networking, binds
only its private loopback, runs without root privileges or capabilities,
exposes no port and receives no credentials, mounts or application code.
It checks the binary version and accepts only the selected JSON parts
through stdin. No server, database or production dependency persists.

Verify the published collection and key selectors in [gtfs.xr2rml.ttl](https://github.com/oeg-upm/gtfs-bench/blob/f391cf3d3594eb1671ae6f85e619036cdab3915c/mappings/gtfs.xr2rml.ttl).
Execute the corresponding field existence filters using `mongoexport`.
Validate and remove only generated ObjectIds. Compare every remaining
field and duplicate count using SHA-256 commitments to the normalized
row multiset, then use the returned documents for materialization. The
controlled comparison keeps the JSON RML templates for those documents.
Full xR2RML semantics remain separate, including differences in the
publisher's shape and calendar-date subject templates.

One upstream wheelchair boarding predicate also puts an IRI template
inside `xrr:reference` rather than a JSONPath selector. Do not silently
rewrite that term or equate these controlled joins with the unmodified
xR2RML engine output.
