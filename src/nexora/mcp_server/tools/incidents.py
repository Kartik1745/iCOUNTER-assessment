"""Incidents domain: incident records from the graph, linked follow-up tickets from the ticket system."""
from __future__ import annotations

from typing import Any

from nexora.mcp_server.common import Backends, Resolver, clamp, dedupe_sources, doc_source, parse_date, tool_source
from nexora.mcp_server.envelope import BackendUnavailable, ok


def register(srv, b: Backends, r: Resolver, envelope) -> None:
    @srv.tool(description=(
        "List incidents, newest first. Optional filters: service_id (primary service), severity ('Sev-1'), "
        "since (YYYY-MM-DD), customer_id (directly impacted customer). Use this to find 'recent' incidents."))
    @envelope
    async def incidents_list(service_id: str | None = None, severity: str | None = None, since: str | None = None,
                             customer_id: str | None = None, limit: int = 20) -> dict[str, Any]:
        sid, cid, since_d = r.optional(service_id, "Service"), r.optional(customer_id, "Customer"), parse_date(since, "since")
        rows = await b.cypher(
            """MATCH (i:Incident)-[:AFFECTED]->(s:Service)
               WHERE ($sid IS NULL OR s.id = $sid) AND ($sev IS NULL OR toLower(i.severity) = toLower($sev))
                 AND ($since IS NULL OR i.date >= $since)
                 AND ($cid IS NULL OR EXISTS { MATCH (i)-[:IMPACTED]->(:Customer {id: $cid}) })
               OPTIONAL MATCH (i)-[:OWNER_TEAM]->(t:Team)
               RETURN i.id AS incident_id, i.name AS name, i.date AS date, i.severity AS severity,
                      s.id AS primary_service_id, s.name AS primary_service, t.id AS owner_team_id, i.doc_path AS doc_path
               ORDER BY date DESC LIMIT $limit""", sid=sid, sev=severity, since=since_d, cid=cid, limit=clamp(limit, 1, 50))
        return ok(rows, sources=dedupe_sources([doc_source(x["doc_path"], x["incident_id"]) for x in rows]))

    @srv.tool(description="Get one incident: date, severity, summary, root cause, resolution, follow-up, primary service, owner team, incident commander, and runbooks for the primary service.")
    @envelope
    async def incidents_get(incident_id: str) -> dict[str, Any]:
        iid = r.entity(incident_id, "Incident")
        rows = await b.cypher(
            """MATCH (i:Incident {id: $id})-[:AFFECTED]->(s:Service)
               OPTIONAL MATCH (i)-[:OWNER_TEAM]->(t:Team)
               OPTIONAL MATCH (i)-[:COMMANDED_BY]->(e:Employee)
               OPTIONAL MATCH (rb:Runbook)-[:APPLIES_TO]->(s)
               RETURN i {.*} AS i, s {.id, .name} AS service, t {.id, .name} AS team, e {.id, .name, .title, .team_id} AS commander,
                      collect(DISTINCT rb {.id, .name, .doc_path}) AS runbooks""", id=iid)
        row = rows[0]
        i = row["i"]
        data = {"incident_id": iid, "name": i["name"], "date": i.get("date"), "severity": i.get("severity"),
                "summary": i.get("summary"), "impact": i.get("impact"), "root_cause": i.get("root_cause"),
                "resolution": i.get("resolution"), "follow_up": i.get("follow_up"), "primary_service": row["service"],
                "owner_team": row["team"], "incident_commander": row["commander"], "runbooks_for_primary_service": row["runbooks"]}
        return ok(data, sources=dedupe_sources([doc_source(i["doc_path"], iid)] + [doc_source(x["doc_path"]) for x in row["runbooks"]]))

    @srv.tool(description=(
        "What an incident affected: customers and products the KB states were impacted (with the KB sentence), the primary service, "
        "and services that depend on the primary service (inferred from the graph, not stated in the incident doc)."))
    @envelope
    async def incidents_get_impact(incident_id: str) -> dict[str, Any]:
        iid = r.entity(incident_id, "Incident")
        rows = await b.cypher(
            """MATCH (i:Incident {id: $id})-[:AFFECTED]->(s:Service)
               OPTIONAL MATCH (i)-[im:IMPACTED]->(x:Entity)
               WITH i, s, collect(DISTINCT {id: x.id, name: x.name, type: x.type, kb_statement: im.note, sources: im.sources}) AS impacted
               OPTIONAL MATCH (d:Service)-[:DEPENDS_ON]->(s)
               RETURN i.doc_path AS doc_path, s {.id, .name} AS service, impacted, collect(DISTINCT d {.id, .name}) AS dependents""", id=iid)
        row = rows[0]
        impacted = [x for x in row["impacted"] if x["id"]]
        data = {"incident_id": iid, "primary_service": row["service"],
                "impacted_customers": [x for x in impacted if x["type"] == "Customer"],
                "impacted_products": [x for x in impacted if x["type"] == "Product"],
                "services_depending_on_primary_service": row["dependents"],
                "note": "services_depending_on_primary_service is graph inference; only impacted_* are stated in the KB."}
        srcs = [doc_source(row["doc_path"], iid)] + [doc_source(p) for x in impacted for p in (x["sources"] or [])]
        return ok(data, sources=dedupe_sources(srcs))

    @srv.tool(description="Follow-up work for an incident: the KB follow-up text, projects that took on the follow-up, and linked tickets with status and assignee.")
    @envelope
    async def incidents_get_followups(incident_id: str) -> dict[str, Any]:
        iid = r.entity(incident_id, "Incident")
        rows = await b.cypher(
            """MATCH (i:Incident {id: $id}) OPTIONAL MATCH (i)-[f:FOLLOW_UP_IN]->(p:Project)
               RETURN i.follow_up AS follow_up, i.doc_path AS doc_path, collect(DISTINCT p {.id, .name, .status}) AS projects""", id=iid)
        warnings, tickets = [], []
        try:
            tickets = await b.pg(
                """SELECT t.ticket_id, t.title, t.status, t.priority, t.assignee_id, e.name AS assignee, t.project_id
                   FROM tickets t LEFT JOIN employees e ON e.employee_id = t.assignee_id
                   WHERE t.incident_id = %s ORDER BY t.ticket_id""", (iid,))
        except BackendUnavailable:
            warnings.append("Ticket system unavailable: linked tickets could not be retrieved.")
        row = rows[0]
        return ok({"incident_id": iid, "follow_up": row["follow_up"], "projects": row["projects"], "tickets": tickets},
                  sources=[doc_source(row["doc_path"], iid)] + [tool_source("tickets_get", t["ticket_id"]) for t in tickets],
                  warnings=warnings)
