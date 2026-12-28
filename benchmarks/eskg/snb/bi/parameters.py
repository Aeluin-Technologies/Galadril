"""DuckDB factor curation following the pinned upstream paramgen/paramgen.py."""

import hashlib
import json
from datetime import date, timedelta
from pathlib import Path

import duckdb

_FACTORS = (
    "cityNumPersons",
    "cityPairsNumFriends",
    "companyNumEmployees",
    "countryNumMessages",
    "countryNumPersons",
    "countryPairsNumFriends",
    "creationDayAndLengthCategoryNumMessages",
    "creationDayAndTagNumMessages",
    "creationDayAndTagClassNumMessages",
    "creationDayNumMessages",
    "languageNumPosts",
    "lengthNumMessages",
    "people2Hops",
    "people4Hops",
    "personDisjointEmployerPairs",
    "personNumFriends",
    "tagClassNumMessages",
    "tagClassNumTags",
    "tagNumMessages",
    "tagNumPersons",
    "sameUniversityConnected",
)
_TEMPORAL = (
    "personDays",
    "personKnowsPersonDays",
    "personStudyAtUniversityDays",
    "personWorkAtCompanyDays",
)
_STEPS = (
    "1",
    "2_tagClassAndWindowNumMessages",
    "2a",
    "2b",
    "3",
    "4",
    "5",
    "6",
    "7",
    "8_tagAndWindowNumMessages",
    "8a",
    "8b",
    "9",
    "10a",
    "10b",
    "11",
    "12",
    "13",
    "14a",
    "14b",
    "15a_core",
    "15a",
    "15b",
    "16a",
    "16b",
    "17",
    "18",
    "19a",
    "19b",
    "20a",
    "20_sameUniversityKnows",
    "20b_comp",
    "20b_twohop",
    "20b",
)
VARIANTS = (
    "1",
    "2a",
    "2b",
    "3",
    "4",
    "5",
    "6",
    "7",
    "8a",
    "8b",
    "9",
    "10a",
    "10b",
    "11",
    "12",
    "13",
    "14a",
    "14b",
    "15a",
    "15b",
    "16a",
    "16b",
    "17",
    "18",
    "19a",
    "19b",
    "20a",
    "20b",
)


def days() -> tuple[str, ...]:
    """The official publication schedule starts on 29 November 2012."""
    return tuple(
        (date(2012, 11, 29) + timedelta(days=i)).isoformat() for i in range(33)
    )


def connect(root: Path, database: str) -> duckdb.DuckDBPyConnection:
    """Bound database threads, RAM and external spill on disposable Linux scratch."""
    return duckdb.connect(
        str(root / database),
        config={
            "threads": "4",
            "memory_limit": "4GB",
            "max_temp_directory_size": "7GB",
            "autoload_known_extensions": "false",
            "autoinstall_known_extensions": "false",
        },
    )


def generate(root: Path, scripts: dict[str, str]) -> None:
    """Execute every reviewed parameter template in original dependency order."""
    with connect(root, "parameters.db") as db:
        db.execute("SET threads=1")
        for name in (*_FACTORS, *_TEMPORAL):
            path = str(root / "factors" / name / "*.parquet")
            if name in _TEMPORAL:
                db.execute(
                    f"""CREATE TABLE {name}_window AS SELECT * EXCLUDE (creationDay, deletionDay)
                    FROM read_parquet(?) WHERE creationDay < TIMESTAMP '2012-11-29'
                    AND deletionDay > TIMESTAMP '2013-01-01'""",
                    [path],
                )
            else:
                db.execute(
                    f"CREATE TABLE {name} AS SELECT * FROM read_parquet(?)",
                    [path],
                )
        db.execute(
            "INSERT INTO personKnowsPersonDays_window SELECT Person2Id, Person1Id FROM personKnowsPersonDays_window"
        )
        for step in _STEPS:
            sql = scripts[f"paramgen/paramgen-queries/pg-{step}.sql"]
            db.execute(f"CREATE TABLE q{step} AS {sql}")
        for variant in VARIANTS:
            path = root / f"bi-{variant}.csv"
            db.execute(f"COPY q{variant} TO '{path}' (HEADER, DELIMITER '|')")
            content = path.read_bytes()
            count = len(content.splitlines()) - 1
            if count <= 0:
                raise ValueError(f"No substitution parameters for {variant}")
            print(
                json.dumps(
                    {
                        "variant": variant,
                        "parameter_rows": count,
                        "sha256": hashlib.sha256(content).hexdigest(),
                    }
                ),
                flush=True,
            )
    (root / "parameters.db").unlink()
