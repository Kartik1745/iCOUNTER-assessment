"""Shared plumbing for MCP tools: backend access with timeouts + circuit breakers, entity resolution,
JSON-safe rows and citation helpers."""
from __future__ import annotations

import asyncio
import datetime as dt
import difflib
import uuid
from decimal import Decimal
from typing import Any

import psycopg
import psycopg_pool
from neo4j import RoutingControl
from neo4j.exceptions import Neo4jError, ServiceUnavailable, SessionExpired

from nexora.config import settings
from nexora.db.neo4j import async_driver
from nexora.db.postgres import make_pool
from nexora.kb.aliases import AliasIndex, type_of
from nexora.mcp_server.breaker import CircuitBreaker
from nexora.mcp_server.envelope import BackendUnavailable, ToolError

INJECTED_PARAMS = {"actor"}  # set by the application from the authenticated user, never by the model
WRITE_TOOLS = {"tickets_create", "tickets_add_comment", "tickets_update_status"}  # execute only after user confirmation


def jsonable(value: Any) -> Any:
    if isinstance(value, (dt.datetime, dt.date)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, list):
        return [jsonable(v) for v in value]
    if isinstance(value, dict):
        return {k: jsonable(v) for k, v in value.items()}
    return value


def doc_source(doc_path: str | None, label: str = "") -> dict | None:
    return {"citation": f"doc:{doc_path}", "label": label or doc_path} if doc_path else None


def tool_source(tool: str, record_id: str, label: str = "") -> dict:
    return {"citation": f"tool:{tool}:{record_id}", "label": label or record_id}


def dedupe_sources(sources: list[dict | None]) -> list[dict]:
    seen, out = set(), []
    for s in sources:
        if s and s["citation"] not in seen:
            seen.add(s["citation"])
            out.append(s)
    return out


class Backends:
    """Postgres pool + Neo4j driver behind per-backend circuit breakers and hard timeouts."""

    def __init__(self) -> None:
        self.pool: psycopg_pool.AsyncConnectionPool | None = None
        self.driver = None
        self.breakers = {"postgres": CircuitBreaker("postgres"), "neo4j": CircuitBreaker("neo4j")}
        self.timeout = settings().backend_timeout_s

    async def start(self) -> None:
        self.pool = make_pool()
        await self.pool.open(wait=False)  # start even if Postgres is down; calls fail fast instead
        self.driver = async_driver()

    async def stop(self) -> None:
        if self.pool:
            await self.pool.close()
        if self.driver:
            await self.driver.close()

    def _guard(self, name: str) -> CircuitBreaker:
        br = self.breakers[name]
        if br.is_open():
            raise BackendUnavailable(name, "circuit open after repeated failures; retry later")
        return br

    async def pg(self, sql: str, params: tuple | list = ()) -> list[dict]:
        br = self._guard("postgres")
        try:
            async with asyncio.timeout(self.timeout):
                async with self.pool.connection() as conn:
                    cur = await conn.execute(sql, params)
                    rows = await cur.fetchall() if cur.description else []
        except (psycopg.OperationalError, psycopg_pool.PoolTimeout, TimeoutError, OSError) as e:
            br.record_failure()
            raise BackendUnavailable("postgres", type(e).__name__) from e
        br.record_success()
        return [jsonable(r) for r in rows]

    async def cypher(self, query: str, **params) -> list[dict]:
        br = self._guard("neo4j")
        try:
            async with asyncio.timeout(self.timeout):
                records, _, _ = await self.driver.execute_query(query, params, routing_=RoutingControl.READ)
        except (ServiceUnavailable, SessionExpired, TimeoutError, OSError) as e:
            br.record_failure()
            raise BackendUnavailable("neo4j", type(e).__name__) from e
        except Neo4jError as e:  # a query bug, not an outage
            raise ToolError("internal_error", "Graph query failed.") from e
        br.record_success()
        return [jsonable(r.data()) for r in records]


class Resolver:
    """Turn user/model-supplied identifiers or names into canonical IDs, or raise not_found with suggestions."""

    def __init__(self, catalog: AliasIndex):
        self.cat = catalog

    def entity(self, value: str, typ: str) -> str:
        v = (value or "").strip()
        if not v:
            raise ToolError("invalid_args", f"A {typ.lower()} identifier or name is required.")
        if v.upper() in self.cat.entity_names and type_of(v.upper()) == typ:
            return v.upper()
        ids = self.cat.ids_in(v, {typ})
        if ids:
            return ids[0]
        for alias, eid in self.cat.aliases.items():
            if alias.lower() == v.lower() and type_of(eid) == typ:
                return eid
        candidates = {eid: name for eid, name in self.cat.entity_names.items() if type_of(eid) == typ}
        pool = list(candidates) + list(candidates.values())
        close = difflib.get_close_matches(v, pool, n=3, cutoff=0.4)
        suggestions = sorted({c if c in candidates else next(k for k, n in candidates.items() if n == c) for c in close})
        raise ToolError("not_found", f"No {typ.lower()} matches '{value}'.",
                        suggestions=[f"{s} ({candidates[s]})" for s in suggestions] or [f"{k} ({n})" for k, n in candidates.items()])

    def optional(self, value: str | None, typ: str) -> str | None:
        return None if value in (None, "") else self.entity(value, typ)


def clamp(value: int, lo: int, hi: int) -> int:
    return max(lo, min(hi, int(value)))


def parse_date(value: str | None, field: str) -> str | None:
    if value in (None, ""):
        return None
    try:
        return dt.date.fromisoformat(value[:10]).isoformat()
    except ValueError:
        raise ToolError("invalid_args", f"{field} must be an ISO date (YYYY-MM-DD), got '{value}'.")
