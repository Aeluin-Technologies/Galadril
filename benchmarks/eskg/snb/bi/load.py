"""DuckDB compatibility adapter for the pinned Umbra schema, load and daily DML."""

import json
import re
import shutil
import time
from pathlib import Path

import duckdb

_STATIC = ("Organisation", "Place", "Tag", "TagClass")
_KNOWS = "Person_knows_Person"
_DYNAMIC = (
    "Comment",
    "Forum",
    "Forum_hasMember_Person",
    "Forum_hasTag_Tag",
    "Person",
    "Person_hasInterest_Tag",
    _KNOWS,
    "Person_studyAt_University",
    "Person_workAt_Company",
    "Comment_hasTag_Tag",
    "Post_hasTag_Tag",
    "Person_likes_Comment",
    "Person_likes_Post",
    "Post",
)
_DELETES = (
    "Person",
    "Person_likes_Post",
    "Person_likes_Comment",
    "Forum",
    "Forum_hasMember_Person",
    "Post",
    "Comment",
    _KNOWS,
)
_MERGED = {
    "Comment_hasTag_Tag": "Message_hasTag_Tag",
    "Post_hasTag_Tag": "Message_hasTag_Tag",
    "Person_likes_Comment": "Person_likes_Message",
    "Person_likes_Post": "Person_likes_Message",
}


def adapt(sql: str) -> str:
    """Remove Umbra-only placement and join hints and its large message ART key."""
    sql = re.sub(r" WITH \(storage = paged\)", "", sql, flags=re.IGNORECASE)
    return sql.replace("FORCEORDER(", "(").replace(
        "MessageId bigint primary key", "MessageId bigint not null"
    )


def deletions(script: str) -> str:
    """Freeze the subtree before mutation and target the merged physical tag table."""
    prefix, split, tail = script.partition(
        "DELETE FROM Message\nUSING Post_Delete_candidates_unique"
    )
    _, end, friendship = tail.partition("-- DEL8:")
    if not split or not end:
        raise ValueError("Unexpected deletion script")
    return (
        prefix
        + """
        DELETE FROM Forum_hasTag_Tag USING Forum_Delete_candidates_unique f
            WHERE Forum_hasTag_Tag.ForumId = f.id;
        CREATE TEMP TABLE doomed AS
          WITH RECURSIVE tree(id) AS (
            (SELECT id FROM Post_Delete_candidates_unique UNION SELECT id FROM Comment_Delete_candidates)
            UNION
            SELECT m.MessageId FROM tree JOIN Message m ON m.ParentMessageId = tree.id
          ) SELECT id FROM tree;
        DELETE FROM Person_likes_Message USING doomed d WHERE Person_likes_Message.MessageId = d.id;
        DELETE FROM Message_hasTag_Tag USING doomed d WHERE Message_hasTag_Tag.MessageId = d.id;
        DELETE FROM Message USING doomed d WHERE Message.MessageId = d.id;
        DROP TABLE doomed;
        -- DEL8:"""
        + friendship
    )


def _count(db: duckdb.DuckDBPyConnection, sql: str) -> int:
    result: tuple[object, ...] | None = db.execute(sql).fetchone()
    if not result or type(result[0]) is not int or result[0] < 0:
        raise ValueError("Missing or invalid BI count")
    return result[0]


def copy_relation(
    db: duckdb.DuckDBPyConnection, table: str, folder: Path, required: bool
) -> int:
    """Load a pinned relation, mirroring friendships and counting input rows once."""
    total = 0
    for part in sorted(folder.glob("part-*.csv.gz")):
        if not re.fullmatch(r"[/a-zA-Z0-9._=-]+", str(part)):
            raise ValueError("Unexpected worker path")
        options = f"FROM '{part}' (FORMAT CSV, HEADER TRUE, DELIMITER '|', QUOTE '', ESCAPE '', AUTO_DETECT FALSE)"
        total += _count(db, f"COPY {table} {options}")
        if table == _KNOWS:
            _count(
                db, f"COPY {table} (creationDate,Person2Id,Person1Id) {options}"
            )
    if required and total == 0:
        raise ValueError(f"Missing BI relation {table}")
    return total


_PROJECTED = {
    "Organisation": ("id,type,name,url", ("Organisation_isLocatedIn_Place",)),
    "Place": ("id,name,url,type", ("Place_isPartOf_Place",)),
    "Tag": ("id,name,url", ("Tag_hasType_TagClass",)),
    "TagClass": ("id,name,url", ("TagClass_isSubclassOf_TagClass",)),
    "Forum": ("creationDate,id,title", ("Forum_hasModerator_Person",)),
    "Person": (
        "creationDate,id,firstName,lastName,gender,birthday,locationIP,browserUsed,speaks,email",
        ("Person_isLocatedIn_City",),
    ),
    "Post": (
        "creationDate,id,imageFile,locationIP,browserUsed,language,content,length",
        (
            "Post_hasCreator_Person",
            "Forum_containerOf_Post",
            "Post_isLocatedIn_Country",
        ),
    ),
    "Comment": (
        "creationDate,id,locationIP,browserUsed,content,length",
        (
            "Comment_hasCreator_Person",
            "Comment_isLocatedIn_Country",
            "Comment_replyOf_Post",
            "Comment_replyOf_Comment",
        ),
    ),
}


def project_relation(
    db: duckdb.DuckDBPyConnection, base: Path, entity: str, day: str | None
) -> int:
    """Reconstruct merged FK columns from the catalogued projected BI files."""
    fields, edges = _PROJECTED[entity]
    suffix = f"batch_id={day}" if day else ""
    db.execute(
        f"CREATE TEMP TABLE node_input AS SELECT {fields} FROM {entity} LIMIT 0"
    )
    count = copy_relation(db, "node_input", base / entity / suffix, day is None)
    projections = ["n.*"]
    joins: list[str] = []
    distinct: int | None = None
    if day is not None:
        distinct = _count(db, "SELECT count(DISTINCT id) FROM node_input")
        print(
            json.dumps(
                {
                    "day": day,
                    "project": entity,
                    "copied": count,
                    "nodes": _count(db, "SELECT count(*) FROM node_input"),
                    "distinct": distinct,
                }
            ),
            flush=True,
        )
    for index, edge in enumerate(edges):
        label = f"edge{index}"
        time = "stamp TIMESTAMPTZ," if entity in _DYNAMIC else ""
        db.execute(
            f"CREATE TEMP TABLE {label} ({time} a BIGINT NOT NULL, b BIGINT NOT NULL)"
        )
        copy_relation(db, label, base / edge / suffix, False)
        origin, target = (
            ("b", "a") if edge == "Forum_containerOf_Post" else ("a", "b")
        )
        if day:
            print(
                json.dumps(
                    {
                        "edge": edge,
                        "rows": _count(db, f"SELECT count(*) FROM {label}"),
                        "distinct": _count(
                            db, f"SELECT count(DISTINCT {origin}) FROM {label}"
                        ),
                        "pairs": _count(
                            db, f"SELECT count(DISTINCT (a,b)) FROM {label}"
                        ),
                        "timed": _count(
                            db,
                            f"SELECT count(DISTINCT (stamp,a,b)) FROM {label}",
                        ),
                    }
                ),
                flush=True,
            )
        projections.append(f"{label}.{target}")
        joins.append(f"LEFT JOIN {label} ON n.id = {label}.{origin}")
    if entity == "Person":
        projections = [
            "n.* EXCLUDE (speaks,email)",
            "edge0.b",
            "n.speaks",
            "n.email",
        ]
    if entity == "Comment":
        invalid = _count(
            db,
            f"SELECT count(*) FROM node_input n {' '.join(joins[2:])} WHERE (edge2.b IS NULL) = (edge3.b IS NULL)",
        )
        if invalid:
            raise ValueError("Invalid projected comment parent")
    select = (
        f"SELECT {','.join(projections)} FROM node_input n {' '.join(joins)}"
    )
    if day is not None:
        if distinct != count:
            raise ValueError(
                f"Daily {entity} IDs: {distinct} distinct, {count} copied"
            )
        # Commit private staging before opening the graph mutation transaction.
        db.execute(f"CREATE TEMP TABLE staged_{entity} AS {select}")
        inserted = _count(db, f"SELECT count(*) FROM staged_{entity}")
    else:
        db.execute(f"INSERT INTO {entity} {select}")
        inserted = _count(db, f"SELECT count(*) FROM {entity}")
    staged = _count(db, "SELECT count(*) FROM node_input")
    if inserted != staged or staged != count:
        raise ValueError(
            f"Non-functional {entity} projection inserted={inserted} staged={staged} copied={count}"
        )
    for index in range(len(edges)):
        db.execute(f"DROP TABLE edge{index}")
    db.execute("DROP TABLE node_input")
    return count


def apply_projection(db: duckdb.DuckDBPyConnection, entity: str) -> int:
    """Copy one validated projection into the pending transaction exactly once."""
    staged = _count(db, f"SELECT count(*) FROM staged_{entity}")
    before = _count(db, f"SELECT count(*) FROM {entity}")
    db.execute(f"INSERT INTO {entity} SELECT * FROM staged_{entity}")
    after = _count(db, f"SELECT count(*) FROM {entity}")
    if after - before != staged:
        raise ValueError(
            f"Daily {entity} inserted={after - before} staged={staged}"
        )
    db.execute(f"DROP TABLE staged_{entity}")
    return staged


def _stage_day(db: duckdb.DuckDBPyConnection, batch: Path, day: str) -> None:
    for name in ("Comment", "Forum", "Post", "Person"):
        project_relation(db, batch / "inserts" / "dynamic", name, day)


def projection(db: duckdb.DuckDBPyConnection, batch: Path, day: str) -> None:
    """Check all projected daily FK shapes before loading the full network."""
    _stage_day(db, batch, day)
    db.execute("BEGIN")
    for name in ("Comment", "Forum", "Post", "Person"):
        apply_projection(db, name)
        db.execute(f"TRUNCATE {name}")
    db.execute("COMMIT")


def _insert(
    db: duckdb.DuckDBPyConnection,
    batch: Path,
    day: str | None,
    scripts: dict[str, str],
) -> dict[str, int]:
    folder = batch / ("inserts" if day else "initial_snapshot") / "dynamic"
    counts: dict[str, int] = {}
    before = _count(db, "SELECT count(*) FROM Message")
    for entity in _DYNAMIC:
        if entity in _PROJECTED:
            counts[entity] = (
                apply_projection(db, entity)
                if day
                else project_relation(db, folder, entity, None)
            )
            continue
        source = folder / entity
        if day:
            source /= f"batch_id={day}"
        counts[entity] = copy_relation(
            db, _MERGED.get(entity, entity), source, day is None
        )
    db.execute("""INSERT INTO Message SELECT creationDate, id, id, language, content, imageFile,
        locationIP, browserUsed, length, CreatorPersonId, ContainerForumId, LocationCountryId, NULL FROM Post""")
    db.execute("TRUNCATE Post")
    db.execute(adapt(scripts["umbra/dml/maintain-views.sql"]))
    after = _count(db, "SELECT count(*) FROM Message")
    if after != before + counts["Post"] + counts["Comment"]:
        raise ValueError("Incomplete post and comment ancestry")
    return counts


def precompute(db: duckdb.DuckDBPyConnection, scripts: dict[str, str]) -> None:
    """Refresh all four auxiliary relation sets."""
    for number in (4, 6, 19, 20):
        print(json.dumps({"precompute": number}), flush=True)
        db.execute(adapt(scripts[f"umbra/dml/precomp/bi-{number}.sql"]))


def schema(db: duckdb.DuckDBPyConnection, scripts: dict[str, str]) -> None:
    """Install both pinned relation and deletion templates."""
    db.execute(adapt(scripts["umbra/ddl/schema-composite-merged-fk.sql"]))
    db.execute(adapt(scripts["umbra/ddl/schema-delete-candidates.sql"]))


def initialize(
    db: duckdb.DuckDBPyConnection, scripts: dict[str, str], batch: Path
) -> None:
    """Build the complete initial network with message ancestry and symmetric knows."""
    start = time.monotonic_ns()
    schema(db, scripts)
    static = batch / "initial_snapshot" / "static"
    counts = {
        name: project_relation(db, static, name, None) for name in _STATIC
    }
    counts.update(_insert(db, batch, None, scripts))
    db.execute(scripts["umbra/dml/create-static-materialized-views.sql"])
    precompute(db, scripts)
    db.execute("CHECKPOINT")
    print(
        json.dumps({"initial": counts, "wall_ns": time.monotonic_ns() - start}),
        flush=True,
    )


def _check(db: duckdb.DuckDBPyConnection) -> None:
    for child, key, parent, target in (
        ("Message", "ParentMessageId", "Message", "MessageId"),
        ("Person_likes_Message", "MessageId", "Message", "MessageId"),
        ("Message_hasTag_Tag", "MessageId", "Message", "MessageId"),
        ("Forum_hasTag_Tag", "ForumId", "Forum", "id"),
    ):
        query = f"SELECT count(*) FROM {child} c ANTI JOIN {parent} p ON c.{key}=p.{target} WHERE c.{key} IS NOT NULL"
        if _count(db, query):
            raise ValueError(f"Dangling {child} reference")


def update(
    db: duckdb.DuckDBPyConnection,
    scripts: dict[str, str],
    batch: Path,
    day: str,
) -> None:
    """Apply one bounded day of inserts, cascaded deletes and precomputation."""
    if shutil.disk_usage(batch).free < 2 << 30:
        raise ValueError("Worker scratch limit")
    start = time.monotonic_ns()
    _stage_day(db, batch, day)
    db.execute("BEGIN")
    try:
        inserted = _insert(db, batch, day, scripts)
        deleted: dict[str, int] = {}
        for entity in _DELETES:
            table = f"{entity}_Delete_candidates"
            db.execute(f"DELETE FROM {table}")
            folder = batch / "deletes" / "dynamic" / entity / f"batch_id={day}"
            deleted[entity] = copy_relation(db, table, folder, False)
        if not sum(inserted.values()) or not sum(deleted.values()):
            raise ValueError("Incomplete daily input")
        db.execute(deletions(scripts["umbra/dml/apply-deletes.sql"]))
        precompute(db, scripts)
        db.execute("COMMIT")
    except Exception:
        db.execute("ROLLBACK")
        raise
    db.execute("CHECKPOINT")
    elapsed = time.monotonic_ns() - start
    _check(db)
    print(
        json.dumps(
            {
                "day": day,
                "inserted": inserted,
                "delete_requests": deleted,
                "wall_ns": elapsed,
                "messages": _count(db, "SELECT count(*) FROM Message"),
            }
        ),
        flush=True,
    )
