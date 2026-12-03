"""Exercises every initialized extension in the image produced by Bazel."""

from __future__ import annotations

import json
import subprocess
import time
import unittest
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import cast

from testcontainers.core.container import DockerContainer

ROOT = Path(__file__).absolute().parents[2]
EXTENSIONS = {
    "timescaledb",
    "vector",
    "vectorscale",
    "age",
    "postgis",
    "plpython3u",
    "pg_stat_statements",
    "pg_wait_sampling",
    "pg_repack",
    "pg_trgm",
    "pg_textsearch",
}


def _output_text(output: bytes | Iterator[bytes]) -> str:
    data = output if isinstance(output, bytes) else b"".join(output)
    return data.decode(errors="replace")


def _json_object(value: object) -> dict[str, object]:
    if not isinstance(value, dict):
        raise AssertionError("Expected a PostgreSQL JSON object")
    fields = cast(dict[object, object], value)
    return {key: item for key, item in fields.items() if isinstance(key, str)}


class DatabaseExtensionsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        subprocess.run(
            ["/bin/bash", str(ROOT / "database/load.sh")],
            check=True,
            timeout=600,
        )
        cls.container = (
            DockerContainer("local/galadril-database:test")
            .with_env("POSTGRES_PASSWORD", "galadril-test")
            .with_env("PGPASSWORD", "galadril-test")
            .with_env("POSTGRES_DB", "galadril_test")
            .with_env("GALADRIL_PG_TEXTSEARCH_ENABLED", "true")
            .with_command(
                [
                    "postgres",
                    "-c",
                    "listen_addresses=*",
                    "-c",
                    "shared_preload_libraries=timescaledb,age,pg_cron,pg_stat_statements,pg_wait_sampling,pg_textsearch",
                ]
            )
        )
        cls.addClassCleanup(cls.container.stop)
        cls.container.start()
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline:
            code, _output = cls.container.exec(
                [
                    "pg_isready",
                    "--host=127.0.0.1",
                    "--username=postgres",
                    "--dbname=galadril_test",
                ]
            )
            if code == 0:
                return
            time.sleep(1)
        logs = (
            cls.container.get_wrapped_container()
            .logs()
            .decode(errors="replace")
        )
        raise RuntimeError(
            "Database initialization timed out:\n" + logs[-20000:]
        )

    def sql(self, statement: str, database: str = "galadril_test") -> str:
        code, output = self.container.exec(
            [
                "psql",
                "--host=127.0.0.1",
                "--username=postgres",
                "--dbname=" + database,
                "--no-psqlrc",
                "--tuples-only",
                "--no-align",
                "--set=ON_ERROR_STOP=1",
                "--command",
                statement,
            ]
        )
        text = _output_text(output).strip()
        self.assertEqual(code, 0, text)
        return text

    def test_extensions_are_installed_in_both_databases(self) -> None:
        for database in ("postgres", "galadril_test"):
            with self.subTest(database=database):
                installed = set(
                    self.sql(
                        "SELECT extname FROM pg_extension", database
                    ).splitlines()
                )
                self.assertTrue(EXTENSIONS <= installed, EXTENSIONS - installed)
        self.assertEqual(
            self.sql(
                "SELECT count(*) FROM pg_extension WHERE extname='pg_cron'",
                "postgres",
            ),
            "1",
        )

    def test_timescaledb_creates_and_queries_a_hypertable(self) -> None:
        self.sql(
            "CREATE TABLE samples (at timestamptz NOT NULL, value integer); SELECT create_hypertable('samples', by_range('at')); INSERT INTO samples VALUES (now(), 42)"
        )
        self.assertEqual(self.sql("SELECT sum(value) FROM samples"), "42")
        self.assertEqual(
            self.sql(
                "SELECT count(*) FROM timescaledb_information.hypertables WHERE hypertable_name='samples'"
            ),
            "1",
        )

    def test_vector_and_vectorscale_execute_indexed_search(self) -> None:
        self.sql(
            "CREATE TABLE embeddings (id integer, embedding vector(3)); INSERT INTO embeddings SELECT n, ARRAY[n::real, 1, 0]::vector FROM generate_series(1, 100) n; CREATE INDEX embeddings_diskann ON embeddings USING diskann (embedding vector_cosine_ops)"
        )
        self.assertEqual(
            self.sql("SELECT '[1,2,3]'::vector <-> '[1,2,3]'::vector"), "0"
        )
        self.assertEqual(
            self.sql(
                "SET enable_seqscan=off; SELECT id FROM embeddings ORDER BY embedding <=> '[1,1,0]'::vector LIMIT 1"
            ).splitlines()[-1],
            "1",
        )
        self.assertIn(
            "embeddings_diskann",
            self.sql(
                "SET enable_seqscan=off; EXPLAIN SELECT id FROM embeddings ORDER BY embedding <=> '[1,1,0]'::vector LIMIT 1"
            ),
        )

    def test_bm25_indexes_and_ranks_french_document_content(self) -> None:
        self.sql(
            "CREATE TABLE bm25_proof (id integer, content text); INSERT INTO bm25_proof VALUES (1,'La charte prévoit une procédure en cas d’irrégularité'),(2,'Un laboratoire de chimie'); CREATE INDEX bm25_proof_idx ON bm25_proof USING bm25(content) WITH (text_config='french')"
        )
        self.assertEqual(
            self.sql(
                "SELECT id FROM bm25_proof ORDER BY content <@> to_bm25query('irrégularité', 'bm25_proof_idx') LIMIT 1"
            ),
            "1",
        )
        self.assertIn(
            "bm25_proof_idx",
            self.sql(
                "SET enable_seqscan=off; EXPLAIN SELECT id FROM bm25_proof ORDER BY content <@> to_bm25query('irrégularité', 'bm25_proof_idx') LIMIT 1"
            ),
        )

    def test_document_profiles_use_typed_partial_diskann_columns(self) -> None:
        self.sql(
            "CREATE TABLE retrieval_plan_proof(id integer, profile text, embedding real[], dimensions integer GENERATED ALWAYS AS(cardinality(embedding)) STORED)"
        )
        for dimension in (1024, 2048, 2560, 4096):
            with self.subTest(dimension=dimension):
                index = f"retrieval_plan_{dimension}"
                self.sql(
                    f"INSERT INTO retrieval_plan_proof(id,profile,embedding) SELECT n,'qwen-proof',ARRAY(SELECT CASE WHEN d=n THEN 1::real ELSE .01::real END FROM generate_series(1,{dimension}) d) FROM generate_series(1,64) n; ALTER TABLE retrieval_plan_proof ADD COLUMN ann_{dimension} vector({dimension}) GENERATED ALWAYS AS(CASE WHEN cardinality(embedding)={dimension} THEN embedding::vector({dimension}) END) STORED; CREATE INDEX {index} ON retrieval_plan_proof USING diskann(ann_{dimension} vector_cosine_ops) WHERE dimensions={dimension}; ANALYZE retrieval_plan_proof"
                )
                distance = f"ann_{dimension} <=> (array_fill(.01::real,ARRAY[{dimension}])::vector({dimension}))"
                plan: object = json.loads(
                    self.sql(
                        f"SET enable_seqscan=off; EXPLAIN(ANALYZE,BUFFERS,FORMAT JSON) SELECT id,1-({distance}) AS similarity FROM retrieval_plan_proof WHERE dimensions={dimension} AND profile='qwen-proof' ORDER BY {distance} ASC LIMIT 5"
                    ).removeprefix("SET\n")
                )
                encoded = json.dumps(plan)
                self.assertIn(index, encoded)
                self.assertIn("Index Scan", encoded)
                self.assertIn("Shared Hit Blocks", encoded)

    def test_age_creates_and_queries_a_graph(self) -> None:
        self.sql(
            "LOAD 'age'; SET search_path=ag_catalog,public; SELECT create_graph('extension_test'); SELECT * FROM cypher('extension_test', $$ CREATE (:Entity {value: 42}) $$) AS (value agtype)"
        )
        self.assertEqual(
            self.sql(
                "LOAD 'age'; SET search_path=ag_catalog,public; SELECT * FROM cypher('extension_test', $$ MATCH (n:Entity) RETURN n.value $$) AS (value agtype)"
            ).splitlines()[-1],
            "42",
        )

    def test_postgis_executes_spatial_queries(self) -> None:
        self.assertEqual(
            self.sql("SELECT ST_Distance(ST_Point(0,0), ST_Point(3,4))"), "5"
        )

    def test_plpython_executes_a_function(self) -> None:
        self.sql(
            "CREATE FUNCTION python_answer() RETURNS integer AS $$return 42$$ LANGUAGE plpython3u"
        )
        self.assertEqual(self.sql("SELECT python_answer()"), "42")

    def test_pg_stat_statements_records_queries(self) -> None:
        self.sql("SELECT count(*) FROM pg_class")
        self.assertEqual(
            self.sql(
                "SELECT count(*) > 0 FROM pg_stat_statements WHERE query LIKE '%pg_class%'"
            ),
            "t",
        )

    def test_diagnostics_detect_lock_wait_under_rls(self) -> None:
        self.sql(
            "CREATE ROLE diagnostics_actor; "
            "CREATE TABLE diagnostics_fixture (tenant text, payload integer); "
            "INSERT INTO diagnostics_fixture VALUES ('one', 1), ('two', 2); "
            "ALTER TABLE diagnostics_fixture ENABLE ROW LEVEL SECURITY; "
            "ALTER TABLE diagnostics_fixture FORCE ROW LEVEL SECURITY; "
            "CREATE POLICY tenant_scope ON diagnostics_fixture "
            "USING (tenant = current_setting('app.tenant_id')); "
            "GRANT SELECT, UPDATE ON diagnostics_fixture TO diagnostics_actor"
        )
        scoped = "BEGIN; SET LOCAL ROLE diagnostics_actor; SET LOCAL app.tenant_id = one;"
        self.assertIn(
            "one",
            self.sql(
                scoped + " SELECT tenant FROM diagnostics_fixture; COMMIT"
            ),
        )
        self.assertNotIn(
            "two",
            self.sql(
                scoped + " SELECT tenant FROM diagnostics_fixture; COMMIT"
            ),
        )
        lock = " SELECT * FROM diagnostics_fixture FOR UPDATE;"
        snapshot = (ROOT / "database/diagnostics/snapshot.sql").read_text()
        with ThreadPoolExecutor(max_workers=2) as sessions:
            blocker = sessions.submit(
                self.sql, scoped + lock + " SELECT pg_sleep(8); COMMIT"
            )
            deadline = time.monotonic() + 5
            while "t" != self.sql(
                "SELECT EXISTS (SELECT FROM pg_stat_activity WHERE wait_event = 'PgSleep')"
            ):
                self.assertLess(time.monotonic(), deadline)
                time.sleep(0.1)
            waiter = sessions.submit(self.sql, scoped + lock + " COMMIT")
            while True:
                report = _json_object(
                    cast(object, json.loads(self.sql(snapshot)))
                )
                blocked = report["blocked_sessions"]
                if not isinstance(blocked, int):
                    raise AssertionError(
                        "Expected an integer blocked session count"
                    )
                if blocked > 0:
                    break
                self.assertLess(time.monotonic(), deadline)
                time.sleep(0.1)
            blocker.result(timeout=10)
            waiter.result(timeout=10)
        waits = report["waits"]
        if not isinstance(waits, list):
            raise AssertionError("Expected a PostgreSQL wait event list")
        self.assertIn(
            "Lock",
            {
                _json_object(entry)["wait_type"]
                for entry in cast(list[object], waits)
            },
        )
        self.assertNotIn("diagnostics_fixture", json.dumps(report))

    def test_pg_wait_sampling_collects_wait_events(self) -> None:
        self.sql("SELECT pg_sleep(0.2)")
        self.assertEqual(
            self.sql(
                "SELECT count(*) > 0 FROM pg_wait_sampling_profile WHERE event='PgSleep'"
            ),
            "t",
        )

    def test_pg_repack_reorganizes_a_table(self) -> None:
        self.sql(
            "CREATE TABLE repack_test (id integer PRIMARY KEY); INSERT INTO repack_test SELECT generate_series(1, 100)"
        )
        code, output = self.container.exec(
            [
                "pg_repack",
                "--host=127.0.0.1",
                "--username=postgres",
                "--dbname=galadril_test",
                "--table=public.repack_test",
                "--no-order",
            ]
        )
        self.assertEqual(code, 0, _output_text(output))
        self.assertEqual(self.sql("SELECT count(*) FROM repack_test"), "100")

    def test_pg_trgm_compares_strings(self) -> None:
        self.assertEqual(
            self.sql("SELECT similarity('galadril','galadril')"), "1"
        )

    def test_pg_cron_executes_a_job(self) -> None:
        self.sql(
            "CREATE TABLE cron_result (answer integer); SELECT cron.schedule('extension-test', '1 second', 'INSERT INTO cron_result VALUES (42)')",
            "postgres",
        )
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            if self.sql("SELECT count(*) FROM cron_result", "postgres") != "0":
                self.sql("SELECT cron.unschedule('extension-test')", "postgres")
                return
            time.sleep(1)
        self.fail("pg_cron did not execute the scheduled SQL job")

    def test_application_role_has_no_superuser_or_rls_bypass(self) -> None:
        self.assertEqual(
            self.sql(
                "SELECT rolsuper OR rolbypassrls FROM pg_roles WHERE rolname='galadril_app'"
            ),
            "f",
        )


if __name__ == "__main__":
    unittest.main()
