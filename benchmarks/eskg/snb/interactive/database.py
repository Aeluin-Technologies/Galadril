"""Private, loopback-only PostgreSQL for the official Interactive SQL scripts."""

import json
import os
import pwd
import re
import secrets
import shutil
import subprocess
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from time import monotonic

import psycopg
from eskg.snb.interactive.dataset import materialize
from psycopg import sql


@contextmanager
def cluster(root: Path, scale: int) -> Generator[str, None, None]:
    """Start an unprivileged cluster with a run-specific ephemeral login."""
    tools = root / "pg/bin"
    storage = root / "cluster"
    storage.mkdir(mode=0o700)
    user = (
        pwd.getpwnam("nobody")
        if os.getuid() == 0
        else pwd.getpwuid(os.getuid())
    )
    password = secrets.token_hex(24)
    secret = storage / "init-password"
    secret.write_text(password + "\n")
    secret.chmod(0o600)
    if os.getuid() == 0:
        root.chmod(0o711)
        for file in (storage, secret):
            os.chown(file, user.pw_uid, user.pw_gid)

    def invoke(tool: str, *args: str) -> None:
        subprocess.run(
            [tools / tool, *args],
            user=user.pw_uid,
            group=user.pw_gid,
            extra_groups=[] if os.getuid() == 0 else None,
            env={
                "HOME": str(storage),
                "PATH": os.defpath,
                "LD_LIBRARY_PATH": str(root / "pg/lib"),
            },
            cwd=storage,
            check=True,
            timeout=120,
        )

    invoke(
        "initdb",
        "-D",
        "data",
        "-U",
        "postgres",
        "-E",
        "UTF8",
        "--locale=C",
        "--auth=scram-sha-256",
        f"--pwfile={secret}",
    )
    secret.unlink()
    invoke(
        "pg_ctl",
        "-D",
        "data",
        "-l",
        "postgres.log",
        "-w",
        "-o",
        f"-h 127.0.0.1 -k {storage} -c shared_buffers=512MB -c maintenance_work_mem=256MB -c work_mem={128 if scale == 10 else 32}MB -c timezone=UTC",
        "start",
    )
    try:
        yield password
    finally:
        invoke("pg_ctl", "-D", "data", "-m", "fast", "-w", "stop")


def reload_database(root: Path, scale: int, password: str) -> None:
    """Load upstream DDL in loader order and release each CSV after its last COPY."""
    started = monotonic()
    with psycopg.connect(
        host="127.0.0.1",
        user="postgres",
        dbname="postgres",
        password=password,
        autocommit=True,
    ) as db:
        db.execute("DROP DATABASE IF EXISTS ldbcsnb")
        db.execute("CREATE DATABASE ldbcsnb TEMPLATE template0")
        db.execute("CHECKPOINT")
    initial = materialize(root, scale, "initial")
    for item in (initial, *initial.rglob("*")):
        item.chmod(0o755 if item.is_dir() else 0o644)
    ddl = root / "impls-src/postgres/ddl"
    with psycopg.connect(
        host="127.0.0.1",
        user="postgres",
        dbname="ldbcsnb",
        password=password,
        autocommit=True,
    ) as db:
        for name in (
            "schema",
            "load",
            "schema_constraints",
            "schema_foreign_keys",
        ):
            script = (ddl / (name + ".sql")).read_text()
            statements = re.sub(r"(?m)^--.*", "", script).split(";")
            for index, stmt in enumerate(statements):
                if not stmt.strip():
                    continue
                match = re.search(
                    r"'/data/((?:static|dynamic)/[A-Za-z0-9_]+\.csv)'", stmt
                )
                if match:
                    file = initial / match[1]
                    # The verified release supplies the SQL. Quote only the worker-specific path.
                    path_literal = sql.Literal(str(file)).as_bytes(db)
                    db.execute(
                        stmt.encode("utf-8").replace(
                            match[0].encode("ascii"), path_literal
                        )
                    )
                    if all(
                        match[0] not in rest for rest in statements[index + 1 :]
                    ):
                        file.unlink()
                else:
                    db.execute(stmt.encode("utf-8"))
            print(
                json.dumps(
                    {
                        "phase": name,
                        "sf": scale,
                        "elapsed_s": round(monotonic() - started, 2),
                        "free": shutil.disk_usage(root).free,
                    }
                ),
                flush=True,
            )
        db.execute("ANALYZE")
    shutil.rmtree(initial)


def inserted_rows(password: str) -> int:
    """Read cumulative inserts after driver connections have closed."""
    with psycopg.connect(
        host="127.0.0.1", user="postgres", dbname="ldbcsnb", password=password
    ) as db:
        row = db.execute(
            "SELECT SUM(n_tup_ins)::bigint FROM pg_stat_user_tables"
        ).fetchone()
        if row is None or not isinstance(row[0], int):
            raise ValueError("Missing PostgreSQL insertion statistics")
        return row[0]
