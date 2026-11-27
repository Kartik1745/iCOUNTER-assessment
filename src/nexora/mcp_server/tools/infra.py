"""Infrastructure domain (CMDB / deploy / cert / health systems in Postgres)."""
from __future__ import annotations

from typing import Any

from nexora.mcp_server.common import Backends, Resolver, clamp, parse_date, tool_source
from nexora.mcp_server.envelope import ok


def register(srv, b: Backends, r: Resolver, envelope) -> None:
    @srv.tool(description="List production clusters (region, node count, status), optionally for one service.")
    @envelope
    async def infra_list_clusters(service_id: str | None = None) -> dict[str, Any]:
        sid = r.optional(service_id, "Service")
        rows = await b.pg("SELECT * FROM clusters WHERE %s::text IS NULL OR service_id = %s ORDER BY cluster_id", (sid, sid))
        return ok(rows, sources=[tool_source("infra_list_clusters", x["cluster_id"]) for x in rows])

    @srv.tool(description="Current health for one service or all services: status, 30-day availability, p95 latency, error rate.")
    @envelope
    async def infra_get_service_health(service_id: str | None = None) -> dict[str, Any]:
        sid = r.optional(service_id, "Service")
        rows = await b.pg("SELECT * FROM service_health WHERE %s::text IS NULL OR service_id = %s ORDER BY service_id", (sid, sid))
        return ok(rows, sources=[tool_source("infra_get_service_health", x["service_id"]) for x in rows])

    @srv.tool(description="Deployments, newest first. Filters: service_id, since (YYYY-MM-DD), status ('succeeded','rolled_back','failed'). Includes the related incident if any.")
    @envelope
    async def infra_list_deployments(service_id: str | None = None, since: str | None = None, status: str | None = None,
                                     limit: int = 20) -> dict[str, Any]:
        sid, since_d = r.optional(service_id, "Service"), parse_date(since, "since")
        rows = await b.pg(
            """SELECT * FROM deployments WHERE (%(sid)s::text IS NULL OR service_id = %(sid)s)
                 AND (%(since)s::date IS NULL OR deployed_at >= %(since)s::date) AND (%(st)s::text IS NULL OR status = %(st)s)
               ORDER BY deployed_at DESC LIMIT %(lim)s""", {"sid": sid, "since": since_d, "st": status, "lim": clamp(limit, 1, 50)})
        return ok(rows, sources=[tool_source("infra_list_deployments", x["deployment_id"]) for x in rows])

    @srv.tool(description="TLS certificates per cluster: expiry, days to expiry, chain validity, whether automated rotation is enabled. Optional service filter or expiring_within_days.")
    @envelope
    async def infra_get_certificates(service_id: str | None = None, expiring_within_days: int | None = None) -> dict[str, Any]:
        sid = r.optional(service_id, "Service")
        rows = await b.pg(
            """SELECT *, floor(extract(epoch FROM (not_after - now())) / 86400)::int AS days_to_expiry FROM certificates
               WHERE (%(sid)s::text IS NULL OR service_id = %(sid)s)
                 AND (%(days)s::int IS NULL OR not_after <= now() + make_interval(days => %(days)s::int))
               ORDER BY not_after""", {"sid": sid, "days": expiring_within_days})
        return ok(rows, sources=[tool_source("infra_get_certificates", x["cert_id"]) for x in rows])
