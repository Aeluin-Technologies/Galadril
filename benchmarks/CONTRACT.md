# Scientific benchmark contracts v1

The coordinator owns immutable run plans, tenant assignments, seeds, split
ledgers and provenance. The source publisher receives a single role-scoped
projection at a time. It must not be able to read an evaluator mount. The
private scorer receives frozen predictions and truth after the cut. Dataset
authors own selection, units, missingness and chronology. Never infer a
split by shuffling individual observations. Keep recording, scenario and
basin holdouts explicit. A simulator, host-side algorithm or offline score
is never evidence of a Galadril end-to-end result.

Python packages live in `benchmarks/science/<owner>`, using absolute
`science.<owner>` imports. The shared Bazel target
`//benchmarks/science:contracts` exports `science.contracts`. Every package
has a BUILD.bazel, __init__.py, focused tests and a README. Use Python
3.13, strict types, Pydantic v2 at untrusted boundaries, pinned Bazel
dependencies and uv. Domain objects below are frozen dataclasses with
keyword fields. All numeric samples must be finite. Work in batches.

* `Artifact(key: str, url: str, sha256: str, size: int)` contains one
  immutable HTTPS source. key is a single portable filename. A dataset
  lock is JSON with dataset, version, license, source (canonical URL)
  and artifacts (array of these objects). Keep locks in the owner package.
  `science.store.materialize(artifact: Artifact, cache: Path) -> Path`
  returns a verified local blob. Cache and truth stay outside runfiles.
* `Observation(index: int, timestamp: str, values: tuple[tuple[str, str], ...])`
  carries a zero-based sequence index, original timestamp or documented
  sample coordinate, and ordered channel/value text pairs. Use stable
  opaque channel aliases. No scenario, tenant, origin path, labels, causal
  edges, target values, station coordinates or provenance in this projection.
  Missing cells are empty strings. `science.contracts.csv_bytes(rows:
  Sequence[Observation]) -> bytes` produces UTF-8 CSV with LF, header
  index,timestamp followed by channel aliases. A chunk retains absolute
  indices. One chunk never crosses a recording or split boundary.
* Dataset packages `causrca` and `rivers` export
  `observations(source: Path, selection: str) -> Iterator[Observation]`
  for one verified artifact and one documented deterministic selection.
  Keep separate evaluator interfaces in the owning package, record any
  non-official transformations. Do not execute untrusted dataset code.
* `science.engine.discover(rows: Sequence[Observation], max_lag: int)
  -> tuple[Edge, ...]` is a host-only Amarth adapter.
  `Edge(source: str, target: str, lag: int)` uses nonnegative lag in samples.
  `science.metrics` owns independent diagnostics, never the official scorer.
* `science.transport` publishes only validated, bounded CSV chunks to
  operator-controlled peers. `science.isolation` owns concurrent schedules,
  evidence and comparisons. Isolation probes use reserved local identifiers
  and independent tenant canaries, separate from scientific measurements.
  No shared credentials, automatic grants, or direct Bronze writes.
* A full run must bind the same tenant, immutable revision, selection and
  payload to authorized capture, Bronze, Vision, Silver, LI-ESKG, Amarth,
  Gold and Studio evidence. Missing stages fail closed. Report confirmed,
  denied, unavailable and untested separately. Never mix live, offline and
  fixture measurements. Keep high-cardinality evidence out of OTLP.
