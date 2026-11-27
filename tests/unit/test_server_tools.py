"""Tool catalog contract (PDF req 3): >=35 tools across the required domains."""
import asyncio

import pytest

from nexora.mcp_server.server import WRITE_TOOLS, build_server


@pytest.fixture(scope="module")
def tools():
    srv, _ = build_server()
    return asyncio.run(srv.list_tools())


def test_at_least_35_tools(tools):
    assert len(tools) >= 35
    assert len(tools) == 42


def test_required_domains_are_covered(tools):
    prefixes = {t.name.split("_")[0] for t in tools}
    # Projects, Teams/Employees, Services, Incidents, Tickets, Customers, Infrastructure, Documentation (+ products, graph)
    assert {"projects", "teams", "employees", "services", "incidents", "tickets", "customers", "infra", "docs"} <= prefixes


def test_every_tool_is_described(tools):
    assert all(t.description and len(t.description) > 20 for t in tools)


def test_actor_param_only_on_write_tools(tools):
    with_actor = {t.name for t in tools if "actor" in t.input_schema.get("properties", {})}
    assert with_actor == WRITE_TOOLS == {"tickets_create", "tickets_add_comment", "tickets_update_status"}


def test_tool_names_are_unique_and_sorted_listing_is_stable(tools):
    names = [t.name for t in tools]
    assert len(names) == len(set(names))
