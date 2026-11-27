"""Tickets domain (ticket system in Postgres). The three write tools require user confirmation in the app;
their `actor` argument is injected by the application from the authenticated user, never chosen by the model."""
from __future__ import annotations

from typing import Any, Literal

from nexora.mcp_server.common import Backends, Resolver, clamp, tool_source
from nexora.mcp_server.envelope import ToolError, ok

STATUSES = ("open", "in_progress", "blocked", "done")
Status = Literal["open", "in_progress", "blocked", "done"]
TICKET_COLS = "t.ticket_id, t.title, t.status, t.priority, t.type, t.service_ids, t.incident_id, t.project_id, t.team_id, t.assignee_id, e.name AS assignee, t.updated_at"


def _require_actor(actor: str) -> str:
    if not actor or not actor.strip():
        raise ToolError("invalid_args", "actor is required for write operations and is supplied by the application.")
    return actor.strip()


def register(srv, b: Backends, r: Resolver, envelope) -> None:
    async def _get(ticket_id: str) -> dict:
        rows = await b.pg(f"SELECT {TICKET_COLS}, t.description, t.reporter_id, t.created_by_user, t.created_at FROM tickets t "
                          "LEFT JOIN employees e ON e.employee_id = t.assignee_id WHERE t.ticket_id = upper(%s)", (ticket_id.strip(),))
        if not rows:
            raise ToolError("not_found", f"No ticket {ticket_id}.")
        return rows[0]

    async def _check_employee(emp_id: str | None) -> None:
        if emp_id and not await b.pg("SELECT 1 FROM employees WHERE employee_id = %s", (emp_id,)):
            raise ToolError("invalid_args", f"Unknown assignee {emp_id}.")

    @srv.tool(description=(
        "Search tickets. Filters: query (title/description text), status ('open','in_progress','blocked','done', or 'active' = anything not done), "
        "service_id, team_id, assignee_id, project_id, incident_id. Use status='active' for 'open tickets' in the everyday sense."))
    @envelope
    async def tickets_search(query: str | None = None, status: str | None = None, service_id: str | None = None,
                             team_id: str | None = None, assignee_id: str | None = None, project_id: str | None = None,
                             incident_id: str | None = None, limit: int = 25) -> dict[str, Any]:
        if status and status not in STATUSES + ("active",):
            raise ToolError("invalid_args", f"status must be one of {STATUSES + ('active',)}")
        sid, tid = r.optional(service_id, "Service"), r.optional(team_id, "Team")
        pid, iid = r.optional(project_id, "Project"), r.optional(incident_id, "Incident")
        q = f"%{query.strip()}%" if query else None
        rows = await b.pg(
            f"""SELECT {TICKET_COLS} FROM tickets t LEFT JOIN employees e ON e.employee_id = t.assignee_id
                WHERE (%(q)s::text IS NULL OR t.title ILIKE %(q)s OR t.description ILIKE %(q)s)
                  AND (%(st)s::text IS NULL OR (%(st)s = 'active' AND t.status <> 'done') OR t.status = %(st)s)
                  AND (%(sid)s::text IS NULL OR %(sid)s = ANY(t.service_ids))
                  AND (%(tid)s::text IS NULL OR t.team_id = %(tid)s)
                  AND (%(aid)s::text IS NULL OR t.assignee_id = upper(%(aid)s))
                  AND (%(pid)s::text IS NULL OR t.project_id = %(pid)s)
                  AND (%(iid)s::text IS NULL OR t.incident_id = %(iid)s)
                ORDER BY t.priority, t.updated_at DESC LIMIT %(lim)s""",
            {"q": q, "st": status, "sid": sid, "tid": tid, "aid": assignee_id, "pid": pid, "iid": iid, "lim": clamp(limit, 1, 100)})
        return ok({"count": len(rows), "tickets": rows}, sources=[tool_source("tickets_get", x["ticket_id"], x["title"]) for x in rows])

    @srv.tool(description="Get one ticket with full description and comments.")
    @envelope
    async def tickets_get(ticket_id: str) -> dict[str, Any]:
        t = await _get(ticket_id)
        comments = await b.pg("SELECT author, body, created_at FROM ticket_comments WHERE ticket_id = %s ORDER BY comment_id", (t["ticket_id"],))
        return ok({**t, "comments": comments}, sources=[tool_source("tickets_get", t["ticket_id"], t["title"])])

    @srv.tool(description="Tickets linked to an incident (follow-up work), with status and assignee.")
    @envelope
    async def tickets_list_for_incident(incident_id: str) -> dict[str, Any]:
        iid = r.entity(incident_id, "Incident")
        rows = await b.pg(f"SELECT {TICKET_COLS} FROM tickets t LEFT JOIN employees e ON e.employee_id = t.assignee_id "
                          "WHERE t.incident_id = %s ORDER BY t.ticket_id", (iid,))
        return ok({"incident_id": iid, "tickets": rows}, sources=[tool_source("tickets_get", x["ticket_id"], x["title"]) for x in rows])

    @srv.tool(description="WRITE (requires user confirmation): create a ticket for a team, linked to services and optionally an incident/project.")
    @envelope
    async def tickets_create(title: str, description: str, team_id: str, service_ids: list[str],
                             priority: Literal["P1", "P2", "P3", "P4"] = "P3", incident_id: str | None = None,
                             project_id: str | None = None, assignee_id: str | None = None, actor: str = "") -> dict[str, Any]:
        who = _require_actor(actor)
        if not title.strip() or not service_ids:
            raise ToolError("invalid_args", "title and at least one service_id are required.")
        tid = r.entity(team_id, "Team")
        sids = [r.entity(s, "Service") for s in service_ids]
        iid, pid = r.optional(incident_id, "Incident"), r.optional(project_id, "Project")
        await _check_employee(assignee_id)
        rows = await b.pg(
            """INSERT INTO tickets (ticket_id, title, description, status, priority, type, service_ids, incident_id, project_id,
                                    team_id, assignee_id, reporter_id, created_by_user)
               VALUES ('TCK-' || nextval('ticket_seq'), %s, %s, 'open', %s, 'assistant_created', %s, %s, %s, %s, %s, NULL, %s)
               RETURNING ticket_id""", (title.strip(), description.strip(), priority, sids, iid, pid, tid, assignee_id, who))
        return ok(await _get(rows[0]["ticket_id"]), sources=[tool_source("tickets_get", rows[0]["ticket_id"], title)])

    @srv.tool(description="WRITE (requires user confirmation): add a comment to a ticket.")
    @envelope
    async def tickets_add_comment(ticket_id: str, body: str, actor: str = "") -> dict[str, Any]:
        who = _require_actor(actor)
        t = await _get(ticket_id)
        if not body.strip():
            raise ToolError("invalid_args", "comment body is empty.")
        await b.pg("INSERT INTO ticket_comments (ticket_id, author, body) VALUES (%s, %s, %s)", (t["ticket_id"], who, body.strip()))
        await b.pg("UPDATE tickets SET updated_at = now() WHERE ticket_id = %s", (t["ticket_id"],))
        return ok({"ticket_id": t["ticket_id"], "comment_added": True}, sources=[tool_source("tickets_get", t["ticket_id"], t["title"])])

    @srv.tool(description="WRITE (requires user confirmation): change a ticket's status (open, in_progress, blocked, done).")
    @envelope
    async def tickets_update_status(ticket_id: str, status: Status, actor: str = "") -> dict[str, Any]:
        who = _require_actor(actor)
        t = await _get(ticket_id)
        await b.pg("UPDATE tickets SET status = %s, updated_at = now() WHERE ticket_id = %s", (status, t["ticket_id"]))
        await b.pg("INSERT INTO ticket_comments (ticket_id, author, body) VALUES (%s, %s, %s)",
                   (t["ticket_id"], who, f"Status changed from {t['status']} to {status}."))
        return ok({"ticket_id": t["ticket_id"], "previous_status": t["status"], "status": status},
                  sources=[tool_source("tickets_get", t["ticket_id"], t["title"])])
