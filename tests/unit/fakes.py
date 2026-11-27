"""In-memory test doubles with the same interfaces as the Postgres stores, plus a scripted LLM."""
from __future__ import annotations

import asyncio
import copy
import itertools
import uuid

from nexora.agent.llm import LLMResponse, LLMUnavailable
from nexora.agent.mcp_client import ToolOutcome


class MemSessions:
    def __init__(self):
        self.sessions: dict[str, dict] = {}
        self.msgs: list[dict] = []
        self.ev: dict[str, set] = {}
        self._ids = itertools.count(1)

    async def create(self, user_id):
        sid = uuid.uuid4()
        self.sessions[str(sid)] = {"session_id": sid, "user_id": user_id, "title": "New conversation", "summary": "", "summary_upto": 0,
                                 "created_at": "2026-11-26T00:00:00Z", "updated_at": "2026-11-26T00:00:00Z"}
        return self.sessions[str(sid)]

    async def list(self, user_id):
        return [s for s in self.sessions.values() if s["user_id"] == user_id]

    async def get(self, user_id, session_id):
        s = self.sessions.get(str(session_id))
        return dict(s) if s and s["user_id"] == user_id else None

    async def delete(self, user_id, session_id):
        s = await self.get(user_id, session_id)
        return bool(s and self.sessions.pop(str(session_id)))

    async def messages(self, user_id, session_id):
        if not await self.get(user_id, session_id):
            return []
        return [m for m in self.msgs if str(m["session_id"]) == str(session_id)]

    async def next_turn(self, session_id):
        return max([m["turn"] for m in self.msgs if str(m["session_id"]) == str(session_id)], default=0) + 1

    async def add_message(self, session_id, turn, role, content, meta=None):
        mid = next(self._ids)
        self.msgs.append({"message_id": mid, "session_id": session_id, "turn": turn, "role": role, "content": content, "meta": meta or {}})
        return mid

    async def turns_after(self, session_id, after_turn):
        return [{"turn": m["turn"], "role": m["role"], "content": m["content"]} for m in self.msgs
                if str(m["session_id"]) == str(session_id) and m["turn"] > after_turn]

    async def user_texts(self, session_id):
        return [m["content"] for m in self.msgs if str(m["session_id"]) == str(session_id) and m["role"] == "user"]

    async def set_title(self, session_id, title):
        self.sessions[str(session_id)]["title"] = title

    async def update_summary(self, session_id, summary, upto):
        self.sessions[str(session_id)].update(summary=summary, summary_upto=upto)

    async def add_evidence(self, session_id, turn, sources):
        self.ev.setdefault(str(session_id), set()).update(s["citation"] for s in sources)

    async def evidence(self, session_id):
        return set(self.ev.get(str(session_id), set()))


class MemMemories:
    """Exact-text dedupe stands in for embedding similarity; retrieval returns everything for the user."""

    def __init__(self, fail=False):
        self.rows: list[dict] = []
        self.fail = fail
        self.retrieved_for: list[str] = []
        self._ids = itertools.count(1)

    async def save(self, user_id, kind, content, session_id=None):
        for r in self.rows:
            if r["user_id"] == user_id and r["content"].lower() == content.lower():
                r.update(kind=kind, content=content)
                return {"memory_id": r["memory_id"], "action": "updated"}
        mid = next(self._ids)
        self.rows.append({"memory_id": mid, "user_id": user_id, "kind": kind, "content": content})
        return {"memory_id": mid, "action": "created"}

    async def retrieve(self, user_id, query):
        if self.fail:
            raise ConnectionError("db down")
        self.retrieved_for.append(user_id)
        return [r for r in self.rows if r["user_id"] == user_id]

    async def list(self, user_id):
        return [r for r in self.rows if r["user_id"] == user_id]

    async def delete(self, user_id, memory_id):
        before = len(self.rows)
        self.rows = [r for r in self.rows if not (r["user_id"] == user_id and r["memory_id"] == memory_id)]
        return len(self.rows) < before


class MemActions:
    def __init__(self):
        self.rows: dict[str, dict] = {}

    async def create(self, user_id, session_id, tool, args):
        aid = uuid.uuid4()
        self.rows[str(aid)] = {"action_id": aid, "user_id": user_id, "session_id": session_id, "tool": tool, "args": args, "status": "pending"}
        return self.rows[str(aid)]

    async def get(self, user_id, action_id):
        await asyncio.sleep(0)
        a = self.rows.get(str(action_id))
        return a if a and a["user_id"] == user_id else None

    async def claim(self, user_id, action_id, to_status):
        a = self.rows.get(str(action_id))  # check-and-set with no await in between: atomic like UPDATE ... WHERE status='pending'
        if not a or a["user_id"] != user_id or a["status"] != "pending":
            return None
        a["status"] = to_status
        return dict(a)

    async def set_status(self, action_id, status, result):
        self.rows[str(action_id)].update(status=status, result=result)

    async def for_session(self, user_id, session_id):
        return [a for a in self.rows.values() if a["user_id"] == user_id and str(a["session_id"]) == str(session_id)]


class FakePool:
    async def open(self, wait=True):
        pass

    async def close(self):
        pass


def text(t):
    return {"type": "text", "text": t}


def tool_use(name, args, tid=None):
    return {"type": "tool_use", "id": tid or f"tu_{name}_{uuid.uuid4().hex[:6]}", "name": name, "input": args}


def thinking():
    return {"type": "thinking", "thinking": "", "signature": "sig-abc"}


class ScriptedLLM:
    """Each call pops the next scripted content list. Records every request (deep-copied)."""

    def __init__(self, *responses, summary="SUMMARY"):
        self.responses = list(responses)
        self.calls: list[dict] = []
        self.summary = summary
        self.complete_calls: list[str] = []

    async def stream_turn(self, system, messages, tools, on_text, tool_choice=None, session_id=None):
        self.calls.append({"session_id": session_id, "system": system, "messages": copy.deepcopy(messages), "tools": copy.deepcopy(tools), "tool_choice": tool_choice})
        if not self.responses:
            raise AssertionError("LLM called more times than scripted")
        nxt = self.responses.pop(0)
        if isinstance(nxt, Exception):
            raise nxt
        if isinstance(nxt, LLMResponse):
            return nxt
        for b in nxt:
            if b["type"] == "text":
                await on_text(b["text"])
        stop = "tool_use" if any(b["type"] == "tool_use" for b in nxt) else "end_turn"
        return LLMResponse(stop, nxt, {"output_tokens": 1})

    async def complete(self, system, prompt, max_tokens=2000):
        self.complete_calls.append(prompt)
        return self.summary


class FakeGateway:
    def __init__(self, handlers=None):
        self.handlers = handlers or {}
        self.calls: list[tuple] = []
        self.retries_seen: list = []

    async def list_tools(self):
        return [{"name": "projects_get", "description": "Get a project", "input_schema": {"type": "object", "properties": {}}}]

    async def call(self, name, args, actor=None, retries=None):
        await asyncio.sleep(0)  # yield like real I/O so races are observable
        self.calls.append((name, args, actor))
        self.retries_seen.append(retries)
        h = self.handlers.get(name)
        if callable(h):
            return h(args)
        if isinstance(h, ToolOutcome):
            return h
        cite = f"tool:{name}:{next(iter(args.values()), 'x') if args else 'x'}"
        env = {"ok": True, "data": {"echo": args}, "error": None, "sources": [{"citation": cite, "label": cite}], "warnings": [], "injection_flags": []}
        return ToolOutcome(name, True, env, attempts=1)


def error_outcome(name, etype="timeout", message="did not respond"):
    env = {"ok": False, "data": None, "error": {"type": etype, "message": message, "retryable": True, "suggestions": []},
           "sources": [], "warnings": [], "injection_flags": []}
    return ToolOutcome(name, False, env, etype, message, attempts=3)


__all__ = ["FakePool", "MemSessions", "MemMemories", "MemActions", "ScriptedLLM", "FakeGateway", "text", "tool_use", "thinking",
           "error_outcome", "LLMUnavailable", "LLMResponse"]
