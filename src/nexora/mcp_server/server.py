"""Nexora MCP server: 42 enterprise tools over Streamable HTTP.

    python -m nexora.mcp_server.server
"""
from __future__ import annotations

import hmac
from contextlib import asynccontextmanager

from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from starlette.requests import Request
from starlette.responses import JSONResponse

from nexora.config import settings
from nexora.kb.aliases import AliasIndex
from nexora.mcp_server.common import WRITE_TOOLS, Backends, Resolver
from nexora.mcp_server.envelope import envelope
from nexora.mcp_server.faults import MODES, FaultRegistry
from nexora.mcp_server.tools import customers, docs, graph, incidents, infra, projects, services, teams, tickets

DOMAINS = (projects, teams, services, incidents, tickets, customers, infra, docs, graph)


def build_server() -> tuple[MCPServer, Backends]:
    s = settings()
    backends = Backends()
    faults = FaultRegistry()
    resolver = Resolver(AliasIndex.from_catalog(s.kb_dir / "company" / "entity-catalog.md"))

    @asynccontextmanager
    async def lifespan(_server):
        await backends.start()
        try:
            yield {}
        finally:
            await backends.stop()

    srv = MCPServer(
        name="nexora-enterprise",
        instructions="Nexora enterprise systems: projects, teams/employees, services, products, incidents, tickets, customers, "
                     "infrastructure, documentation search and knowledge-graph queries. All tools return a JSON envelope.",
        lifespan=lifespan,
    )
    env = envelope(faults)
    for domain in DOMAINS:
        domain.register(srv, backends, resolver, env)

    @srv.custom_route("/health", methods=["GET"])
    async def health(_request: Request) -> JSONResponse:
        return JSONResponse({"status": "ok", "breakers": {k: v.is_open() for k, v in backends.breakers.items()}})

    @srv.custom_route("/admin/faults", methods=["GET", "POST", "DELETE"])
    async def admin_faults(request: Request) -> JSONResponse:
        """Test-only fault injection. Disabled unless ENABLE_FAULT_INJECTION=true; requires X-Admin-Token."""
        if not s.enable_fault_injection:
            return JSONResponse({"error": "fault injection disabled"}, status_code=404)
        if not hmac.compare_digest(request.headers.get("x-admin-token", ""), s.fault_admin_token):
            return JSONResponse({"error": "forbidden"}, status_code=403)
        if request.method == "POST":
            body = await request.json()
            if body.get("mode") not in MODES:
                return JSONResponse({"error": f"mode must be one of {sorted(MODES)}"}, status_code=400)
            faults.set(body.get("tool", "*"), body["mode"])
            if "timeout_sleep_s" in body:
                faults.timeout_sleep_s = float(body["timeout_sleep_s"])
        elif request.method == "DELETE":
            faults.clear(request.query_params.get("tool"))
        return JSONResponse({"faults": faults.modes})

    return srv, backends


def main() -> None:
    s = settings()
    srv, _ = build_server()
    srv.run(
        "streamable-http", host=s.mcp_host, port=s.mcp_port, stateless_http=True, json_response=True,
        transport_security=TransportSecuritySettings(
            enable_dns_rebinding_protection=True, allowed_hosts=[h.strip() for h in s.mcp_allowed_hosts.split(",")]),
    )


if __name__ == "__main__":
    main()
