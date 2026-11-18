"""Postgres connection settings and pooling."""

import os
import time
from collections.abc import Callable, Mapping

import psycopg
import psycopg_pool
from psycopg.conninfo import conninfo_to_dict, make_conninfo

__all__ = [
    "DatabaseConfigError",
    "connect_with_retry",
    "conninfo_from_env",
    "open_pool",
    "redact",
    "session_options",
]


class DatabaseConfigError(Exception):
    """Raised when the environment doesn't say how to reach Postgres."""


def conninfo_from_env(env: Mapping[str, str] = os.environ) -> str:
    """Returns the Postgres conninfo for `env`.

    `JANETT_DATABASE_URL` wins when set. Otherwise the `JANETT_DB_*` parts build it, and the password is required.
    """
    url = env.get("JANETT_DATABASE_URL")
    if url:
        return url
    password = env.get("JANETT_DB_PASSWORD")
    if not password:
        raise DatabaseConfigError("JANETT_DB_PASSWORD is required")
    return make_conninfo(
        host=env.get("JANETT_DB_HOST", "db"),
        port=env.get("JANETT_DB_PORT", "5432"),
        dbname=env.get("JANETT_DB_NAME", "postgres"),
        user=env.get("JANETT_DB_USER", "postgres"),
        password=password,
    )


def redact(conninfo: str) -> str:
    """Returns `conninfo` with any password replaced by `***`, safe to log."""
    parts = conninfo_to_dict(conninfo)
    if "password" not in parts:
        return conninfo
    return make_conninfo(**{**parts, "password": "***"})


def session_options(conninfo: str, search_path: str | None = None) -> str:
    """Returns the `options` a janett-ai connection to `conninfo` sets: exact float output, then the options that
    `conninfo` already names, then `search_path` when given.

    The Supabase image sets `extra_float_digits = 0`, which rounds float output to 15 significant digits. Any value
    above 0 gives the shortest text that reads back as the same float.
    """
    parts = ["-c extra_float_digits=1"]
    if existing := conninfo_to_dict(conninfo).get("options"):
        parts.append(existing)
    if search_path:
        parts.append(f"-c search_path={search_path}")
    return " ".join(parts)


def open_pool(
    conninfo: str, *, search_path: str | None = None, min_size: int = 1, max_size: int = 8
) -> psycopg_pool.ConnectionPool:
    """Opens a connection pool, waiting until it holds `min_size` connections.

    Every connection sets `session_options(conninfo, search_path)` at connect time.
    """
    kwargs = {"options": session_options(conninfo, search_path)}
    pool = psycopg_pool.ConnectionPool(conninfo, kwargs=kwargs, min_size=min_size, max_size=max_size, open=False)
    pool.open(wait=True)
    return pool


def connect_with_retry[T](
    connect: Callable[[], T],
    *,
    timeout: float = 60,
    interval: float = 2,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> T:
    """Returns `connect()`, trying again every `interval` seconds while Postgres refuses connections.

    Raises the last `psycopg.OperationalError` once `timeout` seconds have passed. Any other error propagates at once.
    """
    start = clock()
    while True:
        try:
            return connect()
        except psycopg.OperationalError:
            if clock() - start >= timeout:
                raise
            sleep(interval)
