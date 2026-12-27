"""Private logged PostgreSQL benchmark projection on the migrated fixture."""

from collections.abc import Iterator
from contextlib import contextmanager
from time import monotonic_ns

import psycopg
from eskg.capacity.corpus import Population
from psycopg import sql

Database = psycopg.Connection[tuple[object, ...]]
SCHEMA = """
CREATE TABLE cap_entity (
    tenant text NOT NULL, id bigint NOT NULL, kind integer NOT NULL,
    PRIMARY KEY (tenant,id));
CREATE TABLE cap_fact (
    tenant text NOT NULL, occurrence bigint NOT NULL, instant bigint NOT NULL,
    src bigint NOT NULL, dst bigint NOT NULL, relation integer NOT NULL,
    PRIMARY KEY (tenant,occurrence));
CREATE INDEX cap_out ON cap_fact (tenant,src,occurrence);
CREATE INDEX cap_in ON cap_fact (tenant,dst,occurrence);
CREATE TABLE cap_change (
    tenant text NOT NULL, occurrence bigint NOT NULL, version integer NOT NULL,
    corrected boolean NOT NULL,
    PRIMARY KEY (tenant,occurrence,version),
    FOREIGN KEY (tenant,occurrence) REFERENCES cap_fact);
CREATE TABLE cap_support (
    tenant text NOT NULL, child bigint NOT NULL, parent bigint NOT NULL,
    PRIMARY KEY (tenant,child,parent),
    FOREIGN KEY (tenant,child) REFERENCES cap_fact,
    FOREIGN KEY (tenant,parent) REFERENCES cap_fact);
CREATE TEMP TABLE staged_node(id bigint, kind integer) ON COMMIT DROP;
CREATE TEMP TABLE staged_fact(
    occurrence bigint GENERATED ALWAYS AS IDENTITY, instant bigint,
    src bigint, dst bigint, relation integer
) ON COMMIT DROP;
"""


@contextmanager
def connection(port: int, *, loading: bool = False) -> Iterator[Database]:
    """Restrict the client to a dedicated application session on the worker."""
    if not 0 < port <= 65535:
        raise ValueError("Invalid fixture port")
    with psycopg.connect(
        host="127.0.0.1",
        port=port,
        user="galadril_app",
        password="vision_contract",
        dbname="galadril_dev",
        autocommit=True,
        connect_timeout=10,
    ) as conn:
        conn.execute("SET search_path=public,pg_catalog")
        conn.execute("SET app.tenant_id='capacity'")
        conn.execute(
            "SET statement_timeout='30min'"
            if loading
            else "SET statement_timeout='30s'"
        )
        conn.execute("SET lock_timeout='10s'")
        conn.execute("SET work_mem='32MB'")
        conn.execute("SET max_parallel_workers_per_gather=0")
        yield conn


def load(conn: Database, data: Population) -> None:
    """Load every source occurrence and commit the typed indexed projection."""
    if conn.execute(
        "SELECT rolsuper,rolbypassrls,current_setting('fsync'),current_setting('synchronous_commit') FROM pg_roles WHERE rolname=current_user"
    ).fetchone() != (False, False, "on", "on"):
        raise ValueError("Unsafe fixture role or storage settings")
    with conn.transaction():
        conn.execute(SCHEMA)
        for table in ("cap_entity", "cap_fact", "cap_change", "cap_support"):
            conn.execute(
                sql.SQL("""
                ALTER TABLE {t} ENABLE ROW LEVEL SECURITY;
                ALTER TABLE {t} FORCE ROW LEVEL SECURITY;
                CREATE POLICY subject ON {t} USING (tenant=current_setting('app.tenant_id',true))
                    WITH CHECK (tenant=current_setting('app.tenant_id',true));
            """).format(t=sql.Identifier(table))
            )
        with conn.cursor() as cur:
            with cur.copy("COPY staged_node FROM STDIN") as copy:
                for key, kind in data.nodes:
                    copy.write_row((int(key), int(kind)))
            with cur.copy(
                "COPY staged_fact(instant,src,dst,relation) FROM STDIN"
            ) as copy:
                for start in range(0, len(data.events), 50000):
                    for row in data.events[start : start + 50000].tolist():
                        copy.write_row(row)
        nodes = conn.execute(
            "INSERT INTO cap_entity SELECT 'capacity', id,kind FROM staged_node"
        ).rowcount
        facts = conn.execute(
            "INSERT INTO cap_fact SELECT 'capacity', occurrence,instant,src,dst,relation FROM staged_fact"
        ).rowcount
        if nodes != len(data.nodes) or facts != len(data.events):
            raise ValueError("Incomplete load")
        conn.execute("ANALYZE cap_entity")
        conn.execute("ANALYZE cap_fact")


def change(conn: Database, count: int) -> None:
    """Publish a complete correction batch for every hundredth occurrence."""
    with conn.transaction():
        changed = conn.execute(
            "INSERT INTO cap_change SELECT 'capacity',i,2,true FROM generate_series(100,%s::bigint,100) i",
            (count,),
        ).rowcount
        if changed != count // 100 or count % 100:
            raise ValueError("Incorrect update fraction")
    if conn.execute(
        "SELECT count(*) FROM cap_change WHERE version=2 AND corrected AND mod(occurrence,100)=0"
    ).fetchone() != (changed,):
        raise ValueError("Incorrect committed update")


def ancestry(conn: Database, count: int) -> None:
    """Overlay two disjoint ancestry branches with a shared final ancestor."""
    with conn.transaction(), conn.cursor() as cur:
        rows = []
        for i in range(count):
            base = 1 + 50 * i
            for branch in range(1 + i % 2):
                previous = base
                for depth in range(1, 21):
                    parent = base + (40 if depth == 20 else 20 * branch + depth)
                    rows.append((previous, parent))
                    previous = parent
        cur.executemany(
            "INSERT INTO cap_support VALUES ('capacity',%s,%s)", rows
        )
        if cur.rowcount != len(rows):
            raise ValueError("Incomplete ancestry")
        cur.execute("ANALYZE cap_support")
        cur.execute("ANALYZE cap_change")


def _match(
    rows: Iterator[tuple[object, ...]], expected: Iterator[tuple[int, ...]]
) -> int:
    count = 0
    for actual, wanted in zip(rows, expected, strict=True):
        if actual != wanted:
            raise ValueError("Projection mismatch")
        count += 1
    return count


def verify(conn: Database, data: Population, version: int) -> dict[str, int]:
    """Compare every exported row with the independent in-memory source."""
    start = monotonic_ns()
    nodes = _match(
        conn.cursor().stream(
            "SELECT id,kind FROM cap_entity WHERE tenant='capacity' ORDER BY id",
            size=4096,
        ),
        ((int(i), int(t)) for i, t in data.nodes),
    )
    facts = _match(
        conn.cursor().stream(
            """
            SELECT f.occurrence,f.instant,f.src,f.dst,f.relation,
                   COALESCE(c.version,1),COALESCE(c.corrected,false)::integer
            FROM cap_fact f LEFT JOIN cap_change c ON c.tenant=f.tenant
                AND c.occurrence=f.occurrence AND c.version=2
            WHERE f.tenant='capacity' ORDER BY f.occurrence
        """,
            size=4096,
        ),
        (
            (
                i,
                *row,
                1 + int(version == 2 and i % 100 == 0),
                int(version == 2 and i % 100 == 0),
            )
            for start in range(0, len(data.events), 50000)
            for i, row in enumerate(
                data.events[start : start + 50000].tolist(), start + 1
            )
        ),
    )
    if (nodes, facts) != (len(data.nodes), len(data.events)):
        raise ValueError("Incorrect export counts")
    return {
        "entities": nodes,
        "facts": facts,
        "export_and_compare_ns": monotonic_ns() - start,
    }
