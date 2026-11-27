"""ToolGateway (agent-side MCP client): timeouts, bounded retries, response validation, actor injection."""
from typing import Any

import pytest
from mcp.server.mcpserver import MCPServer

from nexora.agent.mcp_client import ToolGateway
from nexora.mcp_server.envelope import envelope, ok
from nexora.mcp_server.faults import FaultRegistry

CALLS: dict[str, int] = {}


def server(faults: FaultRegistry) -> MCPServer:
    srv = MCPServer(name="t")
    env = envelope(faults)

    @srv.tool(description="Read a widget by id.")
    @env
    async def widgets_get(widget_id: str) -> dict[str, Any]:
        CALLS["widgets_get"] = CALLS.get("widgets_get", 0) + 1
        return ok({"id": widget_id}, sources=[{"citation": f"tool:widgets_get:{widget_id}", "label": widget_id}])

    @srv.tool(description="WRITE: create a widget.")
    @env
    async def widgets_create(name: str, actor: str = "") -> dict[str, Any]:
        return ok({"name": name, "created_by": actor})

    return srv


@pytest.fixture(autouse=True)
def reset():
    CALLS.clear()


async def test_tool_definitions_hide_injected_params_and_are_sorted():
    gw = ToolGateway(server(FaultRegistry()), timeout_s=2, retries=0)
    defs = await gw.list_tools()
    assert [d["name"] for d in defs] == ["widgets_create", "widgets_get"]
    create = defs[0]
    assert "actor" not in create["input_schema"]["properties"]
    assert "actor" not in create["input_schema"].get("required", [])


async def test_successful_call_returns_validated_envelope():
    out = await ToolGateway(server(FaultRegistry()), timeout_s=2, retries=0).call("widgets_get", {"widget_id": "W1"})
    assert out.ok and out.envelope["data"] == {"id": "W1"} and out.attempts == 1
    assert out.envelope["sources"][0]["citation"] == "tool:widgets_get:W1"


async def test_actor_is_injected_by_the_gateway_not_the_model():
    gw = ToolGateway(server(FaultRegistry()), timeout_s=2, retries=0)
    out = await gw.call("widgets_create", {"name": "x", "actor": "attacker"}, actor="alice")
    assert out.envelope["data"]["created_by"] == "alice"


async def test_retryable_error_is_retried_then_reported():
    faults = FaultRegistry()
    faults.set("widgets_get", "error")
    out = await ToolGateway(server(faults), timeout_s=2, retries=2, backoff_s=0).call("widgets_get", {"widget_id": "W1"})
    assert not out.ok and out.error_type == "upstream_error" and out.attempts == 3


async def test_timeout_is_bounded_and_retried():
    faults = FaultRegistry(timeout_sleep_s=5)
    faults.set("widgets_get", "timeout")
    out = await ToolGateway(server(faults), timeout_s=0.3, retries=1, backoff_s=0).call("widgets_get", {"widget_id": "W1"})
    assert not out.ok and out.error_type == "timeout" and out.attempts == 2


async def test_malformed_response_is_rejected_not_passed_through():
    faults = FaultRegistry()
    faults.set("widgets_get", "malformed")
    out = await ToolGateway(server(faults), timeout_s=2, retries=2, backoff_s=0).call("widgets_get", {"widget_id": "W1"})
    assert not out.ok and out.error_type == "invalid_response" and out.attempts == 1
    assert "garbled" not in str(out.envelope)


async def test_empty_result_is_ok_but_empty():
    faults = FaultRegistry()
    faults.set("widgets_get", "empty")
    out = await ToolGateway(server(faults), timeout_s=2, retries=0).call("widgets_get", {"widget_id": "W1"})
    assert out.ok and out.envelope["data"] == []


async def test_bad_arguments_surface_as_invalid_args():
    out = await ToolGateway(server(FaultRegistry()), timeout_s=2, retries=2, backoff_s=0).call("widgets_get", {})
    assert not out.ok and out.error_type == "invalid_args" and out.attempts == 1


async def test_unreachable_server_opens_the_circuit():
    gw = ToolGateway("http://127.0.0.1:9/mcp", timeout_s=1, retries=0, backoff_s=0)
    for _ in range(3):
        out = await gw.call("widgets_get", {"widget_id": "W1"})
        assert out.error_type == "tool_server_unavailable"
    out = await gw.call("widgets_get", {"widget_id": "W1"})
    assert out.error_type == "tool_server_unavailable" and "circuit" in out.message and out.attempts == 0


async def test_write_tools_are_never_retried():
    faults = FaultRegistry()
    faults.set("widgets_create", "error")
    gw = ToolGateway(server(faults), timeout_s=2, retries=2, backoff_s=0)
    out = await gw.call("widgets_create", {"name": "x"}, actor="alice", retries=0)
    assert out.attempts == 1


async def test_one_slow_tool_does_not_take_down_every_tool():
    faults = FaultRegistry(timeout_sleep_s=5)
    faults.set("widgets_create", "timeout")
    gw = ToolGateway(server(faults), timeout_s=0.3, retries=2, backoff_s=0)
    for _ in range(3):  # repeated timeouts trip only that tool's breaker
        out = await gw.call("widgets_create", {"name": "x"}, actor="alice", retries=2)
        assert out.error_type in ("timeout", "tool_unavailable")
        assert out.attempts <= 2  # timeouts are retried at most once
    assert (await gw.call("widgets_create", {"name": "x"}, actor="alice")).error_type == "tool_unavailable"
    ok = await gw.call("widgets_get", {"widget_id": "W1"})
    assert ok.ok, ok.message  # other tools on the same server keep working
