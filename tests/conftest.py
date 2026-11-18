"""Shared fixtures: one Postgres container per test session, one schema per test."""

import uuid
from collections.abc import Callable, Iterator

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import make_conninfo
from testcontainers.community.postgres import PostgresContainer

from janett_ai.core.store import Store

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


def _create_schema(conninfo: str) -> str:
    schema = f"t_{uuid.uuid4().hex}"
    with psycopg.connect(conninfo, autocommit=True) as admin:
        admin.execute(sql.SQL("create schema {}").format(sql.Identifier(schema)))
    return schema


def _drop_schema(conninfo: str, schema: str) -> None:
    with psycopg.connect(conninfo, autocommit=True) as admin:
        admin.execute(sql.SQL("drop schema {} cascade").format(sql.Identifier(schema)))


@pytest.fixture
def db_schema(pg_conninfo: str) -> Iterator[tuple[str, str]]:
    """Creates a throwaway schema and yields `(conninfo, search_path)`; drops it afterward."""
    schema = _create_schema(pg_conninfo)
    try:
        yield pg_conninfo, f"{schema},extensions"
    finally:
        _drop_schema(pg_conninfo, schema)


@pytest.fixture
def make_store(pg_conninfo: str) -> Iterator[Callable[..., Store]]:
    """Yields a factory that opens a `Store`, each on a fresh schema; closes them and drops the schemas afterward.

    Pass `search_path=other.search_path` to open a second `Store` on an existing store's schema.
    """
    stores: list[Store] = []
    schemas: list[str] = []

    def build(*, search_path: str | None = None, **kwargs) -> Store:
        if search_path is None:
            schemas.append(_create_schema(pg_conninfo))
            search_path = f"{schemas[-1]},extensions"
        store = Store(pg_conninfo, search_path=search_path, **kwargs)
        stores.append(store)
        return store

    yield build
    for store in stores:
        store.close()
    for schema in schemas:
        _drop_schema(pg_conninfo, schema)


@pytest.fixture
def store(make_store: Callable[..., Store]) -> Store:
    """A migrated and seeded `Store` on a fresh schema."""
    return make_store()
