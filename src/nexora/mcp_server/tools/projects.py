"""Projects domain (graph-backed)."""
from __future__ import annotations

from typing import Any

from nexora.mcp_server.common import Backends, Resolver, dedupe_sources, doc_source
from nexora.mcp_server.envelope import ok


def register(srv, b: Backends, r: Resolver, envelope) -> None:
    @srv.tool(description="List all projects with status, primary team and technical owner. Optional status filter, e.g. 'In progress'.")
    @envelope
    async def projects_list(status: str | None = None) -> dict[str, Any]:
        rows = await b.cypher(
            """MATCH (p:Project) WHERE $status IS NULL OR toLower(p.status) = toLower($status)
               OPTIONAL MATCH (p)-[:PRIMARY_TEAM]->(t:Team)
               RETURN p.id AS project_id, p.name AS name, p.status AS status, t.id AS primary_team_id,
                      t.name AS primary_team, p.technical_owner AS technical_owner, p.doc_path AS doc_path
               ORDER BY p.id""", status=status)
        return ok(rows, sources=dedupe_sources([doc_source(x["doc_path"], x["name"]) for x in rows]))

    @srv.tool(description=(
        "Get one project: description, status, scope, known risks, success metric, and every ownership role "
        "(executive sponsor, technical owner, primary team) plus other teams the KB mentions as involved. "
        "Accepts an ID (PROJ-APOLLO) or name ('Project Apollo', 'Apollo')."))
    @envelope
    async def projects_get(project_id: str) -> dict[str, Any]:
        pid = r.entity(project_id, "Project")
        rows = await b.cypher(
            """MATCH (p:Project {id: $id})
               OPTIONAL MATCH (p)-[:PRIMARY_TEAM]->(t:Team)
               OPTIONAL MATCH (sp:Employee)-[:SPONSORS]->(p)
               OPTIONAL MATCH (ow:Employee)-[:TECH_OWNER_OF]->(p)
               OPTIONAL MATCH (mt:Team)-[m:MENTIONED_AS_INVOLVED]->(p)
               RETURN p {.*} AS p, t {.id, .name} AS team,
                      collect(DISTINCT sp {.id, .name, .title, .team_id}) AS sponsors,
                      collect(DISTINCT ow {.id, .name, .title, .team_id}) AS owners,
                      collect(DISTINCT {team_id: mt.id, team: mt.name, source: m.source, note: m.note}) AS mentioned""", id=pid)
        row = rows[0]
        p = row["p"]
        mentioned = [m for m in row["mentioned"] if m["team_id"]]
        warnings = [
            f"{m['source']} mentions {m['team']} ({m['team_id']}) as involved in {p['name']}, but the project's own doc "
            f"({p['doc_path']}) names {row['team']['name']} ({row['team']['id']}) as primary team. Treat the project doc as canonical."
            for m in mentioned if m["source"] != p["doc_path"] and row["team"]
        ]
        data = {
            "project_id": pid, "name": p["name"], "status": p.get("status"), "description": p.get("description"),
            "scope": p.get("scope", []), "known_risk": p.get("known_risk"), "success_metric": p.get("success_metric"),
            "ownership": {"executive_sponsor": row["sponsors"], "technical_owner": row["owners"], "primary_team": row["team"]},
            "other_teams_mentioned": mentioned,
        }
        return ok(data, sources=dedupe_sources([doc_source(p["doc_path"], p["name"])] + [doc_source(m["source"]) for m in mentioned]),
                  warnings=warnings)

    @srv.tool(description="Services a project involves (from the project's 'Services involved'), each with its owning team; also lists services the project depends on.")
    @envelope
    async def projects_get_services(project_id: str) -> dict[str, Any]:
        pid = r.entity(project_id, "Project")
        rows = await b.cypher(
            """MATCH (p:Project {id: $id})-[rel:INVOLVES|DEPENDS_ON]->(s:Service)
               OPTIONAL MATCH (t:Team)-[:OWNS]->(s)
               RETURN type(rel) AS relation, s.id AS service_id, s.name AS service, t.id AS owner_team_id,
                      t.name AS owner_team, rel.note AS note, rel.source AS source ORDER BY relation DESC, service_id""", id=pid)
        data = {"project_id": pid,
                "services_involved": [x for x in rows if x["relation"] == "INVOLVES"],
                "services_depended_on": [x for x in rows if x["relation"] == "DEPENDS_ON"]}
        return ok(data, sources=dedupe_sources([doc_source(x["source"]) for x in rows]))

    @srv.tool(description="What a project depends on (other projects, services, teams/approvals) with the KB's wording, and which projects depend on it.")
    @envelope
    async def projects_get_dependencies(project_id: str) -> dict[str, Any]:
        pid = r.entity(project_id, "Project")
        out = await b.cypher(
            """MATCH (p:Project {id: $id})-[d:DEPENDS_ON]->(x:Entity)
               RETURN x.id AS id, x.name AS name, x.type AS type, d.note AS note, d.source AS source ORDER BY id""", id=pid)
        inc = await b.cypher(
            """MATCH (x:Project)-[d:DEPENDS_ON]->(p:Project {id: $id})
               RETURN x.id AS id, x.name AS name, d.note AS note, d.source AS source ORDER BY id""", id=pid)
        return ok({"project_id": pid, "depends_on": out, "depended_on_by": inc},
                  sources=dedupe_sources([doc_source(x["source"]) for x in out + inc]))
