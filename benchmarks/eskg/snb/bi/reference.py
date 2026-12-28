"""Compare ordered results with the published SF10 Umbra validation output."""

import csv
import json
import math
import tarfile
from collections.abc import Sequence
from decimal import Decimal
from pathlib import Path, PurePosixPath
from threading import Timer

import duckdb
from eskg.download import fetch
from eskg.snb.bi.parameters import VARIANTS
from eskg.snb.bi.queries import bind
from eskg.snb.compressed import open_zstd
from eskg.snb.manifest import checked_name
from pydantic import TypeAdapter

# Column order follows common/result_mapping.py in LDBC SNB BI 47dd38b4.
_FIELDS = (
    "year isComment lengthCategory messageCount averageMessageLength sumMessageLength percentageOfMessages",
    "tag.name countWindow1 countWindow2 diff",
    "forum.id forum.title forum.creationDate person.id messageCount",
    "person.id person.firstName person.lastName person.creationDate messageCount",
    "person.id replyCount likeCount messageCount score",
    "person1.id authorityScore",
    "relatedTag.name count",
    "person.id score friendsScore",
    "person.id person.firstName person.lastName threadCount messageCount",
    "expertCandidatePerson.id tag.name messageCount",
    "count",
    "messageCount personCount",
    "zombie.id zombieLikeCount totalLikeCount zombieScore",
    "person1.id person2.id city1.name score",
    "weight",
    "person.id messageCountA messageCountB",
    "person1.id messageCount",
    "person1.id person2.id mutualFriendCount",
    "person1.id person2.id totalWeight",
    "person1.id totalWeight",
)
type Rows = list[tuple[object, ...]]
type Case = tuple[dict[str, str], Rows]
_PARAMS = TypeAdapter(dict[str, str])
_RECORDS = TypeAdapter(list[dict[str, str | int | bool | float]])


def _same(expected: object, actual: object) -> bool:
    if (
        type(expected) is float
        and isinstance(actual, (int, float, Decimal))
        and not isinstance(actual, bool)
    ):
        return math.isclose(expected, float(actual), rel_tol=0, abs_tol=0.00001)
    return type(expected) is type(actual) and expected == actual


def matches(
    expected: Sequence[tuple[object, ...]], actual: Sequence[tuple[object, ...]]
) -> bool:
    """Compare every cell in wire order, allowing absolute tolerance on floats only."""
    return len(expected) == len(actual) and all(
        len(left) == len(right)
        and all(_same(x, y) for x, y in zip(left, right, strict=True))
        for left, right in zip(expected, actual, strict=True)
    )


def decode(line: str) -> tuple[str, dict[str, str], Rows]:
    """Reject schema drift before extracting parameters or ordered expected values."""
    number, variant, raw, data = line.split("|", 3)
    if variant not in VARIANTS or variant.rstrip("ab") != number:
        raise ValueError("Invalid reference variant")
    params = _PARAMS.validate_json(raw, strict=True)
    records = _RECORDS.validate_json(data, strict=True)
    if not params or len(records) > 10000:
        raise ValueError(f"Invalid parameter or result count for {variant}")
    columns = _FIELDS[int(number) - 1].split()
    answer: Rows = []
    for record in records:
        if set(record) != set(columns):
            raise ValueError(f"Invalid reference columns for {variant}")
        cells = tuple(record[key] for key in columns)
        if any(
            isinstance(value, float) and not math.isfinite(value)
            for value in cells
        ):
            raise ValueError("Invalid reference scalar")
        answer.append(cells)
    return variant, params, answer


def _lines(root: Path) -> list[str]:
    path = root / "answers.tar.zst"
    fetch(
        "https://datasets.ldbcouncil.org/bi-pre-audit/output-sf10-validation-umbra.tar.zst",
        path,
        max_bytes=333971,
        size=333971,
        sha256="b491c73deb27c53cb8a98a57c06f3fa7d71a298f1b7a34c5a80d076f7bc93dd6",
    )
    names: set[PurePosixPath] = set()
    expanded = 0
    lines: list[str] = []
    with (
        open_zstd(path) as stream,
        tarfile.open(fileobj=stream, mode="r|") as files,
    ):
        for entry in files:
            if entry.isdir():
                continue
            expanded += entry.size
            if (
                not entry.isfile()
                or entry.issparse()
                or entry.size < 0
                or expanded > 3660321
            ):
                raise ValueError("Invalid answer archive")
            name = checked_name(entry.name, names)
            if str(name) == "output/output-sf10/results.csv":
                reader = files.extractfile(entry)
                if reader is None:
                    raise ValueError("Missing validation output")
                with reader:
                    lines = reader.read().decode("utf-8").splitlines()
    if (len(names), expanded) != (12, 3660321) or len(lines) != 840:
        raise ValueError(
            f"Incomplete validation archive with {len(lines)} cases"
        )
    return lines


def cases(root: Path, scripts: dict[str, str]) -> dict[str, list[Case]]:
    """Bind the exact validation parameters, counting differences from the power run."""
    archive: dict[str, list[Case]] = {variant: [] for variant in VARIANTS}
    for line in _lines(root):
        variant, params, expected = decode(line)
        archive[variant].append((params, expected))
    result: dict[str, list[Case]] = {}
    for variant, group in archive.items():
        if len(group) != 30:
            raise ValueError(f"Expected 30 cases for {variant}")
        with (root / f"bi-{variant}.csv").open(
            encoding="utf-8", newline=""
        ) as file:
            generated = list(csv.DictReader(file, delimiter="|"))
        keys = {key.split(":")[0]: key for key in generated[0]}
        template = scripts[f"umbra/queries/bi-{variant.rstrip('ab')}.sql"]
        aligned = 0
        result[variant] = []
        for ordinal, (params, expected) in enumerate(group):
            if keys.keys() != params.keys():
                raise ValueError(f"Invalid substitution keys for {variant}")
            typed = {keys[k]: value for k, value in params.items()}
            bind(template, typed)
            aligned += typed == generated[ordinal % len(generated)]
            result[variant].append((typed, expected))
        print(
            json.dumps(
                {"reference_variant": variant, "aligned_power_inputs": aligned}
            ),
            flush=True,
        )
    return result


def compare(
    db: duckdb.DuckDBPyConnection,
    scripts: dict[str, str],
    validation: dict[str, list[Case]],
) -> None:
    """Measure answer agreement separately from timed execution, failing on any divergence."""
    failures = 0
    for variant, group in validation.items():
        template = scripts[f"umbra/queries/bi-{variant.rstrip('ab')}.sql"]
        different: list[int] = []
        for index, (params, expected) in enumerate(group):
            sql, values = bind(template, params)
            alarm = Timer(90, db.interrupt)
            alarm.start()
            try:
                actual: Rows = db.execute(sql, values).fetchmany(10001)
            finally:
                alarm.cancel()
                alarm.join()
            if not matches(expected, actual):
                different.append(index)
        failures += len(different)
        print(
            json.dumps(
                {
                    "checked_variant": variant,
                    "matched": len(group) - len(different),
                    "differing_ordinals": different,
                }
            ),
            flush=True,
        )
    if failures:
        raise ValueError(f"Umbra comparison discrepancies: {failures} of 840")
