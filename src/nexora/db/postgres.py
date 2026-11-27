"""Postgres access: async connection pool with pgvector registered."""
from __future__ import annotations

import asyncio
from pathlib import Path

import psycopg
from pgvector.psycopg import register_vector, register_vector_async
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from nexora.config import settings

SCHEMA = Path(__file__).with_name("schema.sql")


def apply_schema(dsn: str | None = None) -> None:
    with psycopg.connect(dsn or settings().postgres_dsn, autocommit=True) as conn:
        conn.execute(SCHEMA.read_text())


def connect_sync(dsn: str | None = None) -> psycopg.Connection:
    conn = psycopg.connect(dsn or settings().postgres_dsn, row_factory=dict_row)
    register_vector(conn)
    return conn


# Dead-peer detection: after a DB restart behind Docker's port proxy a pooled TCP connection can stay half-open
# and block forever. Keepalives + a bounded checkout check make the pool discard such connections.
CONN_KWARGS = {"row_factory": dict_row, "connect_timeout": 5, "keepalives": 1, "keepalives_idle": 10,
               "keepalives_interval": 3, "keepalives_count": 3}


async def _configure(conn: psycopg.AsyncConnection) -> None:
    await register_vector_async(conn)
    await conn.set_autocommit(True)


async def _check(conn: psycopg.AsyncConnection) -> None:
    async with asyncio.timeout(2):
        await conn.execute("SELECT 1")


def make_pool(dsn: str | None = None, max_size: int = 10) -> AsyncConnectionPool:
    """Pool is created closed; call `await pool.open()` in the owning service's lifespan."""
    return AsyncConnectionPool(
        dsn or settings().postgres_dsn,
        min_size=1,
        max_size=max_size,
        open=False,
        configure=_configure,
        check=_check,
        kwargs=CONN_KWARGS,
        timeout=settings().backend_timeout_s,
    )


async def query(pool: AsyncConnectionPool, sql: str, params=()) -> list[dict]:
    """Bounded query helper for app-side stores: never hangs longer than 2x the backend timeout."""
    async with asyncio.timeout(settings().backend_timeout_s * 2):
        async with pool.connection() as conn:
            cur = await conn.execute(sql, params)
            return await cur.fetchall() if cur.description else []
