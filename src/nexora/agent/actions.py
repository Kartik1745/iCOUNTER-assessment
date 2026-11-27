"""Human-in-the-loop write actions. The agent can only *propose* ticket writes; they execute after the user confirms
in the UI. This is what makes injected "create a ticket ..." text in a document or tool output harmless."""
from __future__ import annotations

import json
import logging
import uuid

from nexora.db.postgres import query
from nexora.mcp_server.common import WRITE_TOOLS  # noqa: F401  (re-exported for the agent)

log = logging.getLogger("nexora.actions")


def _uuid(value):
    try:
        return uuid.UUID(str(value))
    except ValueError:
        return None


class ActionStore:
    def __init__(self, pool):
        self.pool = pool

    async def _q(self, sql: str, params=()) -> list[dict]:
        return await query(self.pool, sql, params)

    async def create(self, user_id: str, session_id, tool: str, args: dict) -> dict:
        rows = await self._q("INSERT INTO pending_actions (action_id, user_id, session_id, tool, args) VALUES (%s, %s, %s, %s, %s) "
                             "RETURNING action_id, tool, args, status, created_at", (uuid.uuid4(), user_id, session_id, tool, json.dumps(args)))
        return rows[0]

    async def get(self, user_id: str, action_id: str) -> dict | None:
        aid = _uuid(action_id)
        if aid is None:
            return None
        rows = await self._q("SELECT * FROM pending_actions WHERE action_id = %s AND user_id = %s", (aid, user_id))
        return rows[0] if rows else None

    async def claim(self, user_id: str, action_id: str, to_status: str) -> dict | None:
        """Atomically move a pending action to `to_status`; None if it is not this user's pending action."""
        aid = _uuid(action_id)
        if aid is None:
            return None
        rows = await self._q("UPDATE pending_actions SET status = %s, decided_at = now() WHERE action_id = %s AND user_id = %s "
                             "AND status = 'pending' RETURNING *", (to_status, aid, user_id))
        return rows[0] if rows else None

    async def for_session(self, user_id: str, session_id) -> list[dict]:
        return await self._q("SELECT action_id, tool, args, status, result, created_at, decided_at FROM pending_actions "
                             "WHERE user_id = %s AND session_id = %s ORDER BY created_at", (user_id, session_id))

    async def set_status(self, action_id, status: str, result: dict | None) -> None:
        await self._q("UPDATE pending_actions SET status = %s, result = %s, decided_at = now() WHERE action_id = %s",
                      (status, json.dumps(result) if result is not None else None, action_id))


class ActionService:
    def __init__(self, actions, sessions, gateway):
        self.actions, self.sessions, self.gateway = actions, sessions, gateway

    async def decide(self, user: dict, action_id: str, confirm: bool) -> dict:
        # Claim first (atomic check-and-set), so a double-click or concurrent request can never execute twice.
        action = await self.actions.claim(user["user_id"], action_id, "executing" if confirm else "cancelled")
        if action is None:
            existing = await self.actions.get(user["user_id"], action_id)
            if existing is None:
                raise LookupError("action not found")
            raise ValueError(f"action already {existing['status']}")
        if confirm:
            # never retried: a write that timed out may already have happened
            outcome = await self.gateway.call(action["tool"], action["args"], actor=user["username"], retries=0)
            status = "confirmed" if outcome.ok else "failed"
            await self.actions.set_status(action["action_id"], status, outcome.envelope)
            summary = (f"User confirmed {action['tool']}; it succeeded: {json.dumps(outcome.envelope['data'], default=str)[:600]}" if outcome.ok
                       else f"User confirmed {action['tool']}, but it failed: {outcome.message}")
        else:
            status, outcome, summary = "cancelled", None, f"User cancelled proposed {action['tool']}."
        try:  # bookkeeping after the outcome is recorded; a failure here must not make the action re-runnable
            turn = await self.sessions.next_turn(action["session_id"]) - 1
            await self.sessions.add_message(action["session_id"], turn, "event", summary, {"action_id": str(action["action_id"]), "status": status})
            if outcome is not None and outcome.ok:
                await self.sessions.add_evidence(action["session_id"], turn, outcome.sources)
        except Exception:
            log.exception("could not record action event for %s", action["action_id"])
        return {"status": status} if outcome is None else {"status": status, "result": outcome.envelope}
