"""Teams / Employees domain. Team structure from the graph; people and on-call from the HR/on-call systems (Postgres)."""
from __future__ import annotations

from typing import Any

from nexora.mcp_server.common import Backends, Resolver, dedupe_sources, doc_source, tool_source
from nexora.mcp_server.envelope import BackendUnavailable, ToolError, ok


def register(srv, b: Backends, r: Resolver, envelope) -> None:
    @srv.tool(description="List all teams with manager, technical lead, on-call rotation and the services each team owns.")
    @envelope
    async def teams_list() -> dict[str, Any]:
        rows = await b.cypher(
            """MATCH (t:Team) OPTIONAL MATCH (t)-[:OWNS]->(s:Service)
               RETURN t.id AS team_id, t.name AS name, t.manager AS manager, t.technical_lead AS technical_lead,
                      t.oncall_rotation AS oncall_rotation, collect(s.id) AS owned_services, t.doc_path AS doc_path
               ORDER BY team_id""")
        return ok(rows, sources=dedupe_sources([doc_source(x["doc_path"], x["name"]) for x in rows]))

    @srv.tool(description="Get one team: responsibilities, manager, tech lead, owned services, projects it leads, projects it is mentioned in, incidents it owned, policies it owns. Accepts ID (TEAM-PAY) or name.")
    @envelope
    async def teams_get(team_id: str) -> dict[str, Any]:
        tid = r.entity(team_id, "Team")
        rows = await b.cypher(
            """MATCH (t:Team {id: $id})
               OPTIONAL MATCH (t)-[:OWNS]->(s:Service)
               OPTIONAL MATCH (p:Project)-[:PRIMARY_TEAM]->(t)
               OPTIONAL MATCH (t)-[m:MENTIONED_AS_INVOLVED]->(mp:Project)
               OPTIONAL MATCH (i:Incident)-[:OWNER_TEAM]->(t)
               OPTIONAL MATCH (t)-[:OWNS_POLICY]->(pol:Policy)
               RETURN t {.*} AS t, collect(DISTINCT s {.id, .name}) AS services, collect(DISTINCT p {.id, .name}) AS projects,
                      collect(DISTINCT {id: mp.id, name: mp.name, note: m.note, source: m.source}) AS mentioned,
                      collect(DISTINCT i {.id, .name, .severity, .date}) AS incidents,
                      collect(DISTINCT pol {.id, .name, .doc_path}) AS policies""", id=tid)
        row = rows[0]
        t = row["t"]
        mentioned = [m for m in row["mentioned"] if m["id"]]
        data = {"team_id": tid, "name": t["name"], "description": t.get("description"), "manager": t.get("manager"),
                "technical_lead": t.get("technical_lead"), "oncall_rotation": t.get("oncall_rotation"),
                "owned_services": row["services"], "primary_projects": row["projects"],
                "mentioned_in_projects": mentioned, "incidents_owned": row["incidents"], "policies_owned": row["policies"]}
        srcs = [doc_source(t["doc_path"], t["name"])] + [doc_source(m["source"]) for m in mentioned] + [doc_source(p["doc_path"]) for p in row["policies"]]
        return ok(data, sources=dedupe_sources(srcs))

    @srv.tool(description="People on a team from the HR directory (name, title, email, location).")
    @envelope
    async def teams_get_members(team_id: str) -> dict[str, Any]:
        tid = r.entity(team_id, "Team")
        rows = await b.pg("SELECT employee_id, name, title, email, location FROM employees WHERE team_id = %s ORDER BY employee_id", (tid,))
        return ok({"team_id": tid, "members": rows}, sources=[tool_source("teams_get_members", tid)])

    @srv.tool(description="Current on-call rotation for a team: primary and secondary on-call people, shift window, pager, and whether the shift is active now.")
    @envelope
    async def teams_get_oncall(team_id: str) -> dict[str, Any]:
        tid = r.entity(team_id, "Team")
        rows = await b.pg(
            """SELECT r.rotation_id, r.team_id, r.shift_start, r.shift_end, r.pager,
                      (now() BETWEEN r.shift_start AND r.shift_end) AS on_shift_now,
                      p.employee_id AS primary_id, p.name AS primary_name, p.email AS primary_email,
                      s.employee_id AS secondary_id, s.name AS secondary_name, s.email AS secondary_email
               FROM oncall_rotations r JOIN employees p ON p.employee_id = r.primary_employee_id
               JOIN employees s ON s.employee_id = r.secondary_employee_id WHERE r.team_id = %s""", (tid,))
        if not rows:
            raise ToolError("not_found", f"No on-call rotation is registered for {tid}.")
        return ok(rows[0], sources=[tool_source("teams_get_oncall", rows[0]["rotation_id"])])

    @srv.tool(description="Get an employee by ID (EMP-002) or full name: title, team, contact, and their roles in the KB (projects owned/sponsored, incidents commanded).")
    @envelope
    async def employees_get(employee: str) -> dict[str, Any]:
        rows = await b.pg("SELECT * FROM employees WHERE employee_id = upper(%s) OR lower(name) = lower(%s)", (employee.strip(), employee.strip()))
        if not rows:
            names = await b.pg("SELECT employee_id, name FROM employees ORDER BY employee_id")
            import difflib
            close = difflib.get_close_matches(employee, [n["name"] for n in names], n=3, cutoff=0.4)
            raise ToolError("not_found", f"No employee matches '{employee}'.", suggestions=close)
        emp = rows[0]
        warnings, roles = [], []
        try:
            roles = await b.cypher(
                """MATCH (e:Employee {id: $id}) OPTIONAL MATCH (e)-[rel]->(x:Entity)
                   WITH e, collect({relation: type(rel), id: x.id, name: x.name}) AS outgoing
                   OPTIONAL MATCH (i:Incident)-[:COMMANDED_BY]->(e)
                   RETURN outgoing, collect({relation: 'INCIDENT_COMMANDER_OF', id: i.id, name: i.name}) AS commanded""", id=emp["employee_id"])
            roles = [x for x in (roles[0]["outgoing"] + roles[0]["commanded"]) if x["id"]] if roles else []
        except BackendUnavailable:
            warnings.append("Graph backend unavailable: KB roles (projects, incidents) could not be retrieved.")
        return ok({**emp, "kb_roles": roles}, sources=[tool_source("employees_get", emp["employee_id"], emp["name"])], warnings=warnings)

    @srv.tool(description="Search the HR directory by name, title, email or location (case-insensitive substring). Optional team filter.")
    @envelope
    async def employees_search(query: str, team_id: str | None = None) -> dict[str, Any]:
        tid = r.optional(team_id, "Team")
        q = f"%{query.strip()}%"
        rows = await b.pg(
            """SELECT employee_id, name, title, team_id, email, location FROM employees
               WHERE (name ILIKE %s OR title ILIKE %s OR email ILIKE %s OR location ILIKE %s)
                 AND (%s::text IS NULL OR team_id = %s) ORDER BY employee_id""", (q, q, q, q, tid, tid))
        return ok(rows, sources=[tool_source("employees_get", x["employee_id"], x["name"]) for x in rows])
