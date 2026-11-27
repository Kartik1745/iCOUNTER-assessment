"""Integration fixtures: real Postgres, Neo4j and MCP server (Streamable HTTP). No LLM calls.

Requires `make up && make ingest` (MCP server with ENABLE_FAULT_INJECTION=true). Override endpoints with
NEXORA_TEST_MCP_URL / NEXORA_TEST_MCP_ADMIN.
"""
import os

import httpx
import psycopg
import pytest

from nexora.agent.mcp_client import ToolGateway
from nexora.config import settings

MCP_URL = os.environ.get("NEXORA_TEST_MCP_URL", "http://localhost:8001/mcp")
ADMIN = os.environ.get("NEXORA_TEST_MCP_ADMIN", "http://localhost:8001/admin/faults")


def pytest_collection_modifyitems(items):
    try:
        httpx.get(MCP_URL.rsplit("/", 1)[0] + "/health", timeout=2).raise_for_status()
    except Exception:
        skip = pytest.mark.skip(reason=f"MCP server not reachable at {MCP_URL} (run `make up && make ingest`)")
        for item in items:
            item.add_marker(skip)


@pytest.fixture
async def gw():
    g = ToolGateway(MCP_URL, timeout_s=10, retries=1, backoff_s=0.2)
    await g.list_tools()
    return g


class Faults:
    headers = {"x-admin-token": settings().fault_admin_token}

    def set(self, tool, mode, **extra):
        httpx.post(ADMIN, json={"tool": tool, "mode": mode, **extra}, headers=self.headers, timeout=5).raise_for_status()

    def clear(self):
        httpx.delete(ADMIN, headers=self.headers, timeout=5).raise_for_status()


@pytest.fixture
def faults():
    f = Faults()
    if httpx.get(ADMIN, headers=f.headers, timeout=5).status_code == 404:
        pytest.skip("fault injection disabled on the MCP server (set ENABLE_FAULT_INJECTION=true in .env and `make up`)")
    f.clear()
    yield f
    f.clear()


@pytest.fixture
def pg():
    with psycopg.connect(settings().postgres_dsn, autocommit=True) as conn:
        yield conn
