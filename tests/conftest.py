"""Shared fixtures: one Postgres container per test session, one schema per test."""

import uuid
from collections.abc import Iterator

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import make_conninfo
from testcontainers.community.postgres import PostgresContainer

PG_IMAGE = "supabase/postgres:17.11.0.006"
_PASSWORD = "test-password"


class _SupabasePostgres(PostgresContainer):
    """Passes only `POSTGRES_PASSWORD`.

    The Supabase image bootstraps its own `supabase_admin` role and the `postgres` superuser.
    Setting `POSTGRES_USER` or `POSTGRES_DB` makes its init script fail.
    """

    def _configure(self) -> None:
        self.with_env("POSTGRES_PASSWORD", self.password)


@pytest.fixture(scope="session")
def pg_conninfo() -> Iterator[str]:
    """Starts the pgvector-capable Postgres image once and yields its superuser conninfo."""
    with _SupabasePostgres(PG_IMAGE, username="postgres", password=_PASSWORD, dbname="postgres", driver=None) as pg:
        yield make_conninfo(
            host=pg.get_container_host_ip(),
            port=int(pg.get_exposed_port(5432)),
            dbname="postgres",
            user="postgres",
            password=_PASSWORD,
        )


@pytest.fixture
def db_schema(pg_conninfo: str) -> Iterator[tuple[str, str]]:
    """Creates a throwaway schema and yields `(conninfo, search_path)`; drops it afterward."""
    schema = f"t_{uuid.uuid4().hex}"
    with psycopg.connect(pg_conninfo, autocommit=True) as admin:
        admin.execute(sql.SQL("create schema {}").format(sql.Identifier(schema)))
        try:
            yield pg_conninfo, f"{schema},extensions"
        finally:
            admin.execute(sql.SQL("drop schema {} cascade").format(sql.Identifier(schema)))
