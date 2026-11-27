"""Conversation memory: sessions, persisted messages, rolling summary, and the session evidence registry.

Isolation: every method reachable from the API takes `user_id` and filters on it; a session that belongs to
another user is indistinguishable from one that does not exist.
"""
from __future__ import annotations

import json
import uuid
from typing import Any

from nexora.db.postgres import query

SUMMARY_SYSTEM = (
    "You maintain a running summary of a conversation between an employee and an enterprise assistant. "
    "Merge the previous summary with the new turns. Keep: the user's goals and open questions, entities in focus "
    "(with canonical IDs like PROJ-APOLLO, SVC-PAY), key facts already established with their citation keys in "
    "[doc:...] / [tool:...] form, and any actions taken. Drop pleasantries. Max 200 words. Plain text."
)


def _uuid(value: str) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value))
    except ValueError:
        return None


class SessionStore:
    def __init__(self, pool):
        self.pool = pool

    async def _q(self, sql: str, params: Any = ()) -> list[dict]:
        return await query(self.pool, sql, params)

    # -------------------------------------------------- user-scoped (API surface)
    async def create(self, user_id: str) -> dict:
        rows = await self._q("INSERT INTO sessions (session_id, user_id) VALUES (%s, %s) RETURNING session_id, title, created_at, updated_at",
                             (uuid.uuid4(), user_id))
        return rows[0]

    async def list(self, user_id: str) -> list[dict]:
        return await self._q("SELECT session_id, title, created_at, updated_at FROM sessions WHERE user_id = %s ORDER BY updated_at DESC", (user_id,))

    async def get(self, user_id: str, session_id: str) -> dict | None:
        sid = _uuid(session_id)
        if sid is None:
            return None
        rows = await self._q("SELECT * FROM sessions WHERE session_id = %s AND user_id = %s", (sid, user_id))
        return rows[0] if rows else None

    async def delete(self, user_id: str, session_id: str) -> bool:
        sid = _uuid(session_id)
        return bool(sid and await self._q("DELETE FROM sessions WHERE session_id = %s AND user_id = %s RETURNING session_id", (sid, user_id)))

    async def messages(self, user_id: str, session_id: str) -> list[dict]:
        sid = _uuid(session_id)
        if sid is None:
            return []
        return await self._q(
            """SELECT m.message_id, m.turn, m.role, m.content, m.meta, m.created_at FROM messages m
               JOIN sessions s ON s.session_id = m.session_id WHERE m.session_id = %s AND s.user_id = %s ORDER BY m.message_id""",
            (sid, user_id))

    # -------------------------------------------------- internal (called after ownership was checked)
    async def next_turn(self, session_id) -> int:
        rows = await self._q("SELECT coalesce(max(turn), 0) + 1 AS n FROM messages WHERE session_id = %s", (session_id,))
        return rows[0]["n"]

    async def add_message(self, session_id, turn: int, role: str, content: str, meta: dict | None = None) -> int:
        rows = await self._q("INSERT INTO messages (session_id, turn, role, content, meta) VALUES (%s, %s, %s, %s, %s) RETURNING message_id",
                             (session_id, turn, role, content, json.dumps(meta or {}, default=str)))
        await self._q("UPDATE sessions SET updated_at = now() WHERE session_id = %s", (session_id,))
        return rows[0]["message_id"]

    async def turns_after(self, session_id, after_turn: int) -> list[dict]:
        return await self._q("SELECT turn, role, content FROM messages WHERE session_id = %s AND turn > %s ORDER BY message_id",
                             (session_id, after_turn))

    async def user_texts(self, session_id) -> list[str]:
        return [r["content"] for r in await self._q("SELECT content FROM messages WHERE session_id = %s AND role = 'user'", (session_id,))]

    async def set_title(self, session_id, title: str) -> None:
        await self._q("UPDATE sessions SET title = %s WHERE session_id = %s", (title, session_id))

    async def update_summary(self, session_id, summary: str, upto: int) -> None:
        await self._q("UPDATE sessions SET summary = %s, summary_upto = %s WHERE session_id = %s", (summary, upto, session_id))

    async def add_evidence(self, session_id, turn: int, sources: list[dict]) -> None:
        for s in sources:
            await self._q("INSERT INTO evidence (session_id, citation, turn, label) VALUES (%s, %s, %s, %s) ON CONFLICT DO NOTHING",
                          (session_id, s["citation"], turn, s.get("label", "")))

    async def evidence(self, session_id) -> set[str]:
        return {r["citation"] for r in await self._q("SELECT citation FROM evidence WHERE session_id = %s", (session_id,))}


async def maybe_summarize(sessions, llm, session: dict, current_turn: int, recent_turns: int, trigger: int) -> bool:
    """Fold everything except the last `recent_turns` turns into the rolling summary once `trigger` turns are unsummarized."""
    upto = session["summary_upto"]
    if current_turn - upto < trigger:
        return False
    new_upto = current_turn - recent_turns
    rows = [r for r in await sessions.turns_after(session["session_id"], upto) if r["turn"] <= new_upto]
    if not rows:
        return False
    transcript = "\n".join(f"[turn {r['turn']}] {r['role']}: {r['content']}" for r in rows)
    prompt = f"Previous summary:\n{session['summary'] or '(none)'}\n\nNew turns:\n{transcript}\n\nWrite the updated summary."
    summary = await llm.complete(SUMMARY_SYSTEM, prompt)
    await sessions.update_summary(session["session_id"], summary.strip(), new_upto)
    return True
