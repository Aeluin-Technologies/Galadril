"""Verifies the one-shot database entry point against PostgreSQL and AGE."""

import json
from pathlib import Path

import psycopg
import pytest
from testcontainers.community.postgres import PostgresContainer

from galadril_vision.connectors.postgres.admin import main

_DATABASE_IMAGE = (
    "ghcr.io/aeluin-technologies/galadril-database"
    "@sha256:b695275e4ae7fa776b2253d5ab58e83e2f306c10983ae06ecff3d452253d73a9"
)


def test_database_admin_applies_idempotent_rls_migrations_and_age_graph(
    tmp_path: Path,
) -> None:
    with PostgresContainer(
        _DATABASE_IMAGE,
        username="postgres",
        password="postgres",
        dbname="galadril_dev",
        driver=None,
    ).with_env("GALADRIL_APP_PASSWORD", "vision_contract") as container:
        host = container.get_container_host_ip()
        port = container.get_exposed_port(5432)
        config = tmp_path / "postgres.yaml"
        config.write_text(
            json.dumps(
                {
                    "connectors": {
                        "postgres": {
                            "database": "galadril_dev",
                            "host": f"{host}:{port}",
                            "user": "galadril_app",
                            "password": "vision_contract",
                            "graph_name": "admin_contract",
                            "min_connections": 1,
                            "max_connections": 2,
                        },
                    },
                }
            ),
            encoding="utf-8",
        )
        assert main(["--config", str(config)]) == 0
        assert main(["--config", str(config)]) == 0

        with psycopg.connect(
            host=host,
            port=port,
            user="galadril_app",
            password="vision_contract",
            dbname="galadril_dev",
        ) as connection:
            role = connection.execute(
                "SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user"
            ).fetchone()
            assert role == (False, False)

            rls = connection.execute(
                "SELECT relrowsecurity, relforcerowsecurity FROM pg_class "
                "WHERE oid = 'public.pipeline_executions'::regclass"
            ).fetchone()
            assert rls == (True, True)

            receipt = connection.execute(
                "SELECT to_regprocedure('public.vision_record_effect_result"
                "(text,uuid,text,text,integer,bytea,jsonb)') IS NOT NULL"
            ).fetchone()
            assert receipt == (True,)

            connection.execute("SET search_path = ag_catalog, public")
            graph = connection.execute(
                "SELECT count(*) FROM cypher('admin_contract', "
                "$$ MATCH (node) RETURN node $$) AS (result agtype)"
            ).fetchone()
            assert graph == (0,)


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__]))
