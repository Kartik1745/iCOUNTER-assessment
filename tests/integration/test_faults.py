"""Reliability (PDF req 7) against the real stack: injected faults, and real database outages (containers stopped)."""
import subprocess
import time

import httpx
import pytest

from nexora.agent.mcp_client import ToolGateway

from .conftest import MCP_URL

pytestmark = pytest.mark.integration
HEALTH = MCP_URL.rsplit("/", 1)[0] + "/health"


async def test_injected_timeout_is_bounded_and_retried(faults):
    faults.set("docs_search", "timeout", timeout_sleep_s=30)
    gw = ToolGateway(MCP_URL, timeout_s=1.5, retries=1, backoff_s=0)
    t0 = time.monotonic()
    out = await gw.call("docs_search", {"query": "runbook"})
    assert out.error_type == "timeout" and out.attempts == 2 and time.monotonic() - t0 < 6


@pytest.mark.parametrize("mode,expect", [("error", "upstream_error"), ("malformed", "invalid_response")])
async def test_injected_error_and_malformed(faults, mode, expect):
    faults.set("incidents_get", mode)
    out = await ToolGateway(MCP_URL, timeout_s=5, retries=1, backoff_s=0).call("incidents_get", {"incident_id": "INC-1001"})
    assert not out.ok and out.error_type == expect


async def test_injected_empty_result(faults):
    faults.set("tickets_search", "empty")
    out = await ToolGateway(MCP_URL, timeout_s=5, retries=0).call("tickets_search", {"status": "active"})
    assert out.ok and out.envelope["data"] == [] and out.envelope["sources"] == []


async def test_fault_admin_requires_token():
    r = httpx.post(MCP_URL.rsplit("/", 1)[0] + "/admin/faults", json={"tool": "*", "mode": "error"}, headers={"x-admin-token": "wrong"})
    assert r.status_code in (403, 404)


def compose(*args):
    subprocess.run(["docker", "compose", *args], check=True, capture_output=True, timeout=120)


def wait_until(pred, timeout=90):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(2)
    return False


async def _ok(tool, args):
    return (await ToolGateway(MCP_URL, timeout_s=10, retries=0).call(tool, args)).ok


async def test_neo4j_outage_degrades_graph_tools_but_not_postgres_tools():
    gw = ToolGateway(MCP_URL, timeout_s=10, retries=0)
    compose("stop", "neo4j")
    try:
        out = await gw.call("graph_blast_radius", {"service_id": "SVC-ID"})
        assert out.error_type == "backend_unavailable" and out.retryable
        for _ in range(3):  # trip the MCP server's neo4j circuit breaker
            await gw.call("services_get", {"service_id": "SVC-PAY"})
        t0 = time.monotonic()
        fast = await gw.call("projects_get", {"project_id": "PROJ-APOLLO"})
        assert fast.error_type == "backend_unavailable" and "circuit open" in fast.message and time.monotonic() - t0 < 1.5
        assert httpx.get(HEALTH).json()["breakers"]["neo4j"] is True
        # Postgres-backed tools keep working; mixed tools return partial data with a warning
        assert (await gw.call("docs_search", {"query": "payment runbook"})).ok
        emp = await gw.call("employees_get", {"employee": "Mei Wong"})
        assert emp.ok and any("Graph backend unavailable" in w for w in emp.envelope["warnings"])
        rb = await gw.call("docs_find_runbook", {"service_id": "SVC-PAY"})
        assert rb.ok and any("fell back to semantic search" in w for w in rb.envelope["warnings"])
    finally:
        compose("start", "neo4j")
    import asyncio
    for _ in range(45):  # recovers after container restart + breaker cooldown
        if await _ok("services_get", {"service_id": "SVC-PAY"}):
            break
        await asyncio.sleep(2)
    assert await _ok("services_get", {"service_id": "SVC-PAY"})


async def test_postgres_outage_degrades_ticket_tools_but_not_graph_tools():
    from nexora.db.postgres import make_pool
    gw = ToolGateway(MCP_URL, timeout_s=12, retries=0)
    app_pool = make_pool()  # an app-side pool that lives across the outage
    await app_pool.open()
    async with app_pool.connection() as c:
        await c.execute("SELECT 1")
    compose("stop", "postgres")
    try:
        out = await gw.call("tickets_search", {"status": "active"})
        assert out.error_type == "backend_unavailable"
        assert (await gw.call("projects_get", {"project_id": "PROJ-APOLLO"})).ok
        fu = await gw.call("incidents_get_followups", {"incident_id": "INC-1001"})
        assert fu.ok and fu.envelope["data"]["tickets"] == [] and any("Ticket system unavailable" in w for w in fu.envelope["warnings"])
    finally:
        compose("start", "postgres")
    import asyncio
    for _ in range(45):
        if await _ok("tickets_search", {"status": "active"}):
            break
        await asyncio.sleep(2)
    assert await _ok("tickets_search", {"status": "active"})
    # the first query on the long-lived pool after the restart must not hit a dead connection
    async with asyncio.timeout(15):  # regression: used to hang forever on a half-open pooled connection
        async with app_pool.connection() as c:
            assert (await (await c.execute("SELECT 1 AS one")).fetchone())["one"] == 1
    await app_pool.close()
