"""Recompute complete Madrid RDF graphs and independently repair changed maps."""

import json
import os
import resource
import sys
from collections import Counter
from datetime import date, timedelta
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from eskg.download import fetch
from eskg.gtfs.control import Commitment, rebuild, repair
from eskg.gtfs.distribution import csv_reference, differences, distribution
from eskg.gtfs.generated import (
    IMAGE,
    Product,
    generate,
    generated_csv,
    inspect_csv,
    layout,
    verify_counts,
    verify_identity,
)
from eskg.gtfs.maintenance import Snapshot, compare, snapshot
from eskg.gtfs.materialize import Rule
from eskg.gtfs.mongo import MONGO_IMAGE, MONGO_SHA, read_documents, selected
from eskg.gtfs.oxigraph import Answer, Library, engine, execute, rules
from eskg.gtfs.partition import ShapeFiles, checked_graph
from eskg.gtfs.queries import bind
from eskg.gtfs.scenarios import RATES, Feed, Operation, edits, reconcile
from eskg.gtfs.seed import Tables, fixture, required, seed
from eskg.gtfs.source import (
    ARCHIVE,
    ARCHIVE_SHA,
    COMMIT,
    QUERIES,
    inspect_archive,
    inventory,
)
from eskg.gtfs.sql_audit import audit_table
from eskg.gtfs.successor import expand
from eskg.gtfs.trials import trials


def _compile(
    root: Path, members: dict[str, bytes], library: Library, profile: str
) -> tuple[Rule, ...]:
    transport = (
        "json" if profile == "mongo" else profile.replace("live_", "rotation_")
    )
    assignment = layout(transport)
    combined: list[Rule] = []
    for fmt in sorted(set(assignment.values())):
        mapping = root / f"{fmt}.ttl"
        source = "rdb" if fmt == "sql" else fmt
        mapping.write_bytes(members[f"mappings/gtfs-{source}.rml.ttl"])
        compiled = rules(library.Store(), mapping, relational=fmt == "sql")
        combined.extend(
            rule for rule in compiled if assignment[rule.table] == fmt
        )
    if len(combined) != 86 or len({rule.map_id for rule in combined}) != 13:
        raise ValueError("Incomplete combined profile")
    return tuple(combined)


def _facts(stage: str, **fields: object) -> None:
    print(json.dumps({"stage": stage, **fields}, sort_keys=True), flush=True)


def _inputs(
    root: Path, members: dict[str, bytes], scale: int, profile: str
) -> Tables:
    if scale == 0:
        return seed(members["generation/mysql_data/dump-gtfs-new.sql"])
    source = root / "madrid.tar"
    mongo = selected(profile)
    if mongo:
        _facts(
            "mongodb",
            image=MONGO_IMAGE,
            archive=MONGO_SHA,
            collections=mongo,
            profile=profile,
        )
    transport = (
        "json" if profile == "mongo" else profile.replace("live_", "rotation_")
    )
    if profile != "csv":
        generate(source, scale, Product.DISTRIBUTION, profile=transport)
        tables, digests = distribution(source, scale, transport)
        read_documents(
            source, tables, profile, members["mappings/gtfs.xr2rml.ttl"]
        )
        if scale != 1 or profile != "sql":
            source.unlink()
        _facts(
            "generation", image=IMAGE, files=digests, formats=layout(transport)
        )
        return tables
    generate(source, scale)
    tables, digests = generated_csv(source)
    source.unlink()
    _facts("generation", image=IMAGE, files=digests)
    verify_counts(scale, {name: len(rows) for name, rows in tables.items()})
    verify_identity(scale, digests)
    return tables


def _queries(members: dict[str, bytes], tables: Tables) -> dict[str, str]:
    agency = min(required(r, "agency_id") for r in tables["AGENCY"])
    route = min(required(r, "route_id") for r in tables["ROUTES"])
    first = min(
        date.fromisoformat(required(r, "start_date"))
        for r in tables["CALENDAR"]
    )
    day = (first + timedelta(days=1)).isoformat()
    _facts("parameters", agency=agency, route=route, day=day)
    return {
        name: bind(members[name].decode("utf-8-sig"), agency, route, day)
        for name in QUERIES
    }


def _emit(
    root: Path, ruleset: tuple[Rule, ...], tables: Tables
) -> tuple[Commitment, ...]:
    with (root / "facts.nt").open("xb") as stream:
        return rebuild(tables, ruleset, stream)


def _measure(
    root: Path,
    library: Library,
    queries: dict[str, str],
    label: str,
    *,
    disk: Path | None,
    memory: bool = False,
) -> dict[str, Answer]:
    store = (
        library.Store(str(disk / "graph"))
        if disk and not memory
        else library.Store()
    )
    path = root / "facts.nt"
    start = perf_counter_ns()
    if disk:
        store.bulk_load(path=str(path))
    else:
        store.load(path=str(path))
    load = perf_counter_ns() - start
    size = path.stat().st_size
    path.unlink()
    if disk:
        _facts(
            "load",
            case=label,
            storage="memory" if memory else "disk",
            bytes=size,
            load_ns=load,
        )
    if not len(store):
        raise ValueError("Empty RDF graph")
    evidence = Path(os.environ["TEST_UNDECLARED_OUTPUTS_DIR"]) / (
        label + ".jsonl"
    )
    rows: dict[str, int] = {}
    results: dict[str, Answer] = {}
    digest = sha256()
    with evidence.open("xb") as handle:
        for name, query in queries.items():
            answer = execute(store, query, root if disk else None)
            rows[name] = answer.rows
            results[name] = answer
            if disk and answer.wall_ns > 5_000_000_000:
                _facts(
                    "query",
                    case=label,
                    name=name,
                    rows=answer.rows,
                    wall_ns=answer.wall_ns,
                )
            handle.write(
                (
                    json.dumps(
                        {"name": name, **answer.fields()}, sort_keys=True
                    )
                    + "\n"
                ).encode()
            )
            digest.update(name.encode() + answer.bag_sha256.encode())
    usage = resource.getrusage(resource.RUSAGE_SELF)
    _facts(
        "graph",
        case=label,
        triples=len(store),
        bytes=size,
        load_ns=load,
        rows=rows,
        bags=digest.hexdigest(),
        peak_rss_kib=usage.ru_maxrss,
        cpu_s=usage.ru_stime + usage.ru_utime,
        blocks=usage.ru_oublock,
    )
    return results


def _trial(
    root: Path,
    maps: tuple[Rule, ...],
    tables: Tables,
    *,
    parts: ShapeFiles | None = None,
    only: str | None = None,
) -> None:
    base = fixture(tables)
    base.validate()
    first = snapshot(root / "before", maps, tables, parts=parts)
    for position, operation in enumerate(Operation):
        for step, rate in enumerate(RATES):
            if only is not None and only != f"{operation.value}-{rate}":
                continue
            change = edits(base, operation, rate)
            for feed in Feed:
                reconcile(base, change, feed)
            successor = expand(tables, change)
            with TemporaryDirectory(dir=root) as work:
                prior = (tables, first)
                candidate_first = (position + step) % 2 == 0
                if candidate_first:
                    candidate = snapshot(
                        Path(work) / "candidate",
                        maps,
                        successor,
                        prior=prior,
                        parts=parts,
                    )
                    full = snapshot(
                        Path(work) / "full", maps, successor, parts=parts
                    )
                else:
                    full = snapshot(
                        Path(work) / "full", maps, successor, parts=parts
                    )
                    candidate = snapshot(
                        Path(work) / "candidate",
                        maps,
                        successor,
                        prior=prior,
                        parts=parts,
                    )
                compare(candidate, full)

                def counters(sample: Snapshot) -> dict[str, int]:
                    return {
                        "wall_ns": sample.wall_ns,
                        "cpu_ns": sample.cpu_ns,
                        "output_blocks": sample.output_blocks,
                        "logical_bytes": sample.logical_bytes,
                        "segments": sample.writes,
                    }

                _facts(
                    "maintenance",
                    operation=operation.value,
                    rate=rate,
                    selected=change.selected,
                    degenerate=change.degenerate,
                    candidate_first=candidate_first,
                    candidate=counters(candidate),
                    full=counters(full),
                )


def _partitioned(
    root: Path, scale: int, scope: str, members: dict[str, bytes], profile: str
) -> None:
    source = root / "madrid.tar"
    if profile == "csv":
        generate(source, scale)
        with ShapeFiles(root) as parts:
            scan = inspect_csv(source, retain=True, shape_sink=parts.add)
        verify_counts(scale, scan.counts)
        verify_identity(scale, scan.identities)
        tables, digests = scan.tables, scan.identities
    else:
        transport = (
            "json"
            if profile == "mongo"
            else profile.replace("live_", "rotation_")
        )
        generate(source, scale, Product.DISTRIBUTION, profile=transport)
        with ShapeFiles(root) as parts:
            tables, digests = distribution(
                source, scale, transport, shape_sink=parts.add
            )
        mongo = selected(profile)
        if mongo:
            _facts(
                "mongodb",
                image=MONGO_IMAGE,
                archive=MONGO_SHA,
                collections=mongo,
                profile=profile,
            )
            directory = root / "documents"
            directory.mkdir()
            returned = ShapeFiles(directory)
            read_documents(
                source,
                tables,
                profile,
                members["mappings/gtfs.xr2rml.ttl"],
                shapes=(parts, returned),
            )
            if "SHAPES" in mongo:
                parts.cleanup()
                parts = returned
    source.unlink()
    _facts(
        "generation",
        image=IMAGE,
        files=digests,
        buckets=parts.sizes,
        distribution=profile,
    )
    tables["SHAPES"] = [{"shape_id": key} for key in sorted(parts.ids)]
    if scope.startswith("paired:"):
        maps = _compile(root, members, engine(root), profile)
        _trial(
            root, maps, tables, parts=parts, only=scope.removeprefix("paired:")
        )
        parts.cleanup()
        return
    queries = _queries(members, tables)
    base = fixture(tables)
    base.validate()
    if scope != "partitioned":
        operation, rate = scope.split("-")
        if int(rate) not in RATES:
            raise ValueError("Unexpected edit rate")
        case = edits(base, Operation(operation), int(rate))
        for feed in Feed:
            reconcile(base, case, feed)
        tables = expand(tables, case)
        _facts(
            "edit",
            case=scope,
            selected=case.selected,
            degenerate=case.degenerate,
        )
    library = engine(root)
    maps = _compile(root, members, library, profile)
    start = perf_counter_ns()
    with (root / "facts.nt").open("xb") as stream:
        checked = checked_graph(tables, maps, parts, stream)
    parts.cleanup()
    _facts(
        "partitioned",
        case=scope,
        wall_ns=perf_counter_ns() - start,
        rules=len(checked),
        commitment=sha256(
            "".join(item.sha256 for item in checked).encode()
        ).hexdigest(),
    )
    with TemporaryDirectory(dir=root) as work:
        _measure(
            root, library, queries, scope, disk=Path(work), memory=scale == 10
        )


def run(root: Path, scale: int, scope: str, profile: str) -> None:
    """Compare every successor to its frozen base and preserve query artifacts."""
    space = os.statvfs(root)
    available = space.f_bavail * space.f_frsize
    disk = scale >= 10
    if available < (8 << 30 if disk else 512 << 20):
        raise RuntimeError("Insufficient replay scratch")
    _facts(
        "input",
        revision=COMMIT,
        archive=ARCHIVE_SHA,
        scratch_bytes=available,
        profile=f"GTFS-{scale}" if scale else "raw-mysql-seed",
    )
    archive = root / "gtfs.zip"
    fetch(ARCHIVE, archive, max_bytes=64 << 20, sha256=ARCHIVE_SHA)
    members = inspect_archive(archive, inventory())
    archive.unlink()
    if scale == 100 or scope == "partitioned" or "-" in scope:
        _partitioned(root, scale, scope, members, profile)
        return
    if scope == "sql_audit":
        path = root / "madrid.tar"
        generate(path, scale, Product.DISTRIBUTION, profile="sql")
        imported, hashes = distribution(path, scale, "sql")
        reference_rows = csv_reference(path)
        library = engine(root)
        baseline_rules = _compile(root, members, library, "csv")
        for fmt in ("sql", "json", "xml"):
            if Counter(_compile(root, members, library, fmt)) != Counter(
                baseline_rules
            ):
                raise ValueError(f"{fmt} mapping rules differ")
        _facts(
            "sql_sources",
            scale=scale,
            image=IMAGE,
            files=hashes,
            matched_rules=len(baseline_rules),
        )
        for name, imported_rows in imported.items():
            counts = audit_table(name, reference_rows[name], imported_rows)
            mapping = [
                (r.reference, r.predicate, r.datatype)
                for r in baseline_rules
                if r.table == name and r.reference in counts
            ]
            _facts(
                "sql_values",
                table=name,
                rows=len(imported_rows),
                differences=counts,
                mapping=mapping,
            )
        return
    tables = _inputs(root, members, scale, profile)
    library = engine(root)
    compiled = _compile(root, members, library, profile)
    if scope.startswith("trials:"):
        _, mode, operation = scope.split(":")
        trials(root, compiled, tables, scale, Feed(mode), Operation(operation))
        return
    if scope == "maintenance":
        _trial(root, compiled, tables)
        return
    queries = _queries(members, tables)
    base = fixture(tables)
    base.validate()
    started = perf_counter_ns()
    prior = _emit(root, compiled, tables)
    _facts(
        "rebuild",
        case="base",
        wall_ns=perf_counter_ns() - started,
        commitment=sha256(
            "".join(item.sha256 for item in prior).encode()
        ).hexdigest(),
    )
    started = perf_counter_ns()
    independent, checked = repair(
        {key: [] for key in tables}, tables, compiled, prior
    )
    _facts(
        "independent",
        case="base",
        wall_ns=perf_counter_ns() - started,
        rules=checked,
    )
    if independent != prior or checked != len(prior):
        raise ValueError("Independent initial materialization failed")
    with TemporaryDirectory(dir=root) as work:
        answers = _measure(
            root,
            library,
            queries,
            "base",
            disk=Path(work) if disk else None,
            memory=scale == 10 and (scope != "base" or profile != "csv"),
        )
    if scale == 1 and profile == "sql":
        reference = csv_reference(root / "madrid.tar")
        csv_maps = _compile(root, members, library, "csv")
        if _queries(members, reference) != queries:
            raise ValueError("SQL and CSV bound different queries")
        csv_prior = _emit(root, csv_maps, reference)
        baseline = _measure(root, library, queries, "csv-reference", disk=None)
        _facts(
            "sql_difference",
            columns={
                t: differences(reference[t], rows) for t, rows in tables.items()
            },
            changed_rules=[
                i
                for i, pair in enumerate(zip(csv_prior, prior, strict=True))
                if pair[0] != pair[1]
            ],
            bags=[
                name
                for name in queries
                if answers[name].bag_sha256 != baseline[name].bag_sha256
            ],
            counts=[
                name
                for name in queries
                if answers[name].rows != baseline[name].rows
            ],
        )
    if scope in ("base", "memory"):
        return
    for op in Operation if scope == "all" else (Operation(scope),):
        for rate in RATES:
            label = f"{op.value}-{rate}"
            case = edits(base, op, rate)
            for feed in Feed:
                reconcile(base, case, feed)
            successor = expand(tables, case)
            repaired, dirty = repair(tables, successor, compiled, prior)
            complete = _emit(root, compiled, successor)
            if repaired != complete:
                raise ValueError("Incorrect repair at " + label)
            _facts(
                "verified",
                case=label,
                selected=case.selected,
                degenerate=case.degenerate,
                dirty=dirty,
                maps=len(complete),
                commitment=sha256(
                    "".join(item.sha256 for item in complete).encode()
                ).hexdigest(),
            )
            with TemporaryDirectory(dir=root) as work:
                _measure(
                    root,
                    library,
                    queries,
                    label,
                    disk=Path(work) if disk else None,
                    memory=scale == 10,
                )


if __name__ == "__main__":
    scale, scope, profile = int(sys.argv[1]), sys.argv[2], sys.argv[3]
    if scope == "paired" and len(sys.argv) == 4:
        scope = "paired:modify-5"
    if len(sys.argv) != 4:
        allowed = {f"{op.value}-{rate}" for op in Operation for rate in RATES}
        if (
            len(sys.argv) != 5
            or scale not in (1, 10, 100)
            or scope not in ("base", "partitioned", "paired")
            or sys.argv[4] not in allowed
        ):
            raise ValueError(
                "Expected one frozen operation-rate on a base profile"
            )
        scope = "paired:" + sys.argv[4] if scope == "paired" else sys.argv[4]
    with TemporaryDirectory(dir="/tmp") as work:
        run(Path(work), scale, scope, profile)
