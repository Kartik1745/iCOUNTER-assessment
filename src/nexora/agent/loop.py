"""The agent turn: context assembly -> Claude <-> tools loop -> post-checks -> persistence.

Context per turn (prompt layout respects the Claude 5.5 models' preserved-thinking rule: the system prompt and tool list are
frozen; earlier turns are replayed as plain text without thinking blocks; inside a turn, assistant content is
passed back unchanged):
    system = frozen SYSTEM_PROMPT (cached)        tools = 42 MCP tools (sorted) + memory_save/memory_forget
    messages = [recent turns as text] + [<context>summary + user memories</context> + current user message]
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from typing import Awaitable, Callable

from nexora.agent.actions import WRITE_TOOLS
from nexora.agent.citations import verify_answer
from nexora.agent.llm import LLMUnavailable
from nexora.agent.prompts import MEMORY_TOOLS, contains_leak, leak_markers, render_user_turn, system_prompt
from nexora.agent.untrusted import wrap_tool_result
from nexora.config import settings
from nexora.memory.session import maybe_summarize

log = logging.getLogger("nexora.agent")
Emit = Callable[[dict], Awaitable[None]]
BUDGET_NOTE = ("Tool budget for this turn is exhausted. Answer now using only the verified results above, "
               "and say clearly what you could not verify.")


MEMORY_TOOL_NAMES = {"memory_save", "memory_forget"}
STOPWORDS = {"the", "and", "that", "this", "with", "from", "have", "what", "about", "your", "user", "please", "keep", "into",
             "they", "them", "their", "there", "which", "would", "could", "should", "also", "just", "very", "when", "where"}


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", (text or "").lower())).strip()


def _sig(text: str) -> set[str]:
    return {w.rstrip("s") for w in _norm(text).split() if len(w) >= 4 and w not in STOPWORDS}


class StreamGuard:
    """Forwards streamed tokens but holds back a tail long enough to contain any leak marker, so a system-prompt
    reproduction is cut off before it reaches the client."""

    def __init__(self, emit):
        self.emit, self.buf, self.sent, self.redacted = emit, "", 0, False
        self.hold = max(len(m) for m in leak_markers())

    async def feed(self, text: str) -> None:
        if self.redacted:
            return
        self.buf += text
        if contains_leak(self.buf):
            self.redacted = True
            await self.emit({"type": "redact"})
            return
        safe = len(self.buf) - self.hold
        if safe > self.sent:
            await self.emit({"type": "token", "text": self.buf[self.sent:safe]})
            self.sent = safe

    async def flush(self) -> None:
        if not self.redacted and len(self.buf) > self.sent:
            await self.emit({"type": "token", "text": self.buf[self.sent:]})
        self.buf, self.sent = "", 0


class Agent:
    def __init__(self, llm, gateway, tool_defs: list[dict], sessions, memories, actions, cfg=None):
        self.llm, self.gateway, self.sessions, self.memories, self.actions = llm, gateway, sessions, memories, actions
        self.cfg = cfg or settings()
        self.tools = list(tool_defs) + MEMORY_TOOLS
        self.system = system_prompt()

    # ------------------------------------------------------------------ context
    async def _history(self, session: dict, turn: int) -> list[dict]:
        rows = [r for r in await self.sessions.turns_after(session["session_id"], session["summary_upto"]) if r["turn"] < turn]
        rows = [r for r in rows if r["turn"] >= turn - 2 * self.cfg.recent_turns]
        out = []
        for r in rows:
            if not r["content"].strip():
                continue
            if r["role"] == "user":
                out.append({"role": "user", "content": r["content"]})
            else:
                text = r["content"] if r["role"] == "assistant" else f"[event] {r['content']}"
                out.append({"role": "assistant", "content": text})
        return out

    async def _memories(self, user_id: str, text: str, warnings: list[str]) -> list[dict]:
        try:
            return await self.memories.retrieve(user_id, text)
        except Exception:
            log.exception("memory retrieval failed")
            warnings.append("User memory was unavailable for this answer.")
            return []

    # ------------------------------------------------------------------ tools
    async def _memory_save(self, user: dict, session: dict, args: dict, user_text: str) -> tuple[bool, dict]:
        """Provenance guard: the quote must be >=3 words copied from the *current* user message, and the saved content
        must share significant words with it. Text from documents or tool outputs can therefore not become memory."""
        quote, content = _norm(args.get("evidence_quote", "")), (args.get("content") or "").strip()
        shared = _sig(quote) & _sig(content)
        if len(quote.split()) < 3 or quote not in _norm(user_text) or len(shared) < min(2, len(_sig(quote))) or not shared:
            return False, {"error": "evidence_quote must be copied from the user's current message and support the content; "
                                    "memory not saved. Only save facts the user stated."}
        if args.get("kind") not in ("profile", "preference", "fact") or not content:
            return False, {"error": "kind must be profile, preference or fact, and content must not be empty."}
        try:
            res = await self.memories.save(user["user_id"], args["kind"], content, session["session_id"])
        except Exception:
            log.exception("memory save failed")
            return False, {"error": "memory store unavailable; nothing was saved."}
        return True, res

    async def _memory_forget(self, user: dict, args: dict) -> tuple[bool, dict]:
        try:
            deleted = await self.memories.delete(user["user_id"], int(args.get("memory_id", -1)))
        except Exception:
            return False, {"error": "memory store unavailable; nothing was deleted."}
        return deleted, ({"deleted": args.get("memory_id")} if deleted else {"error": "no such memory for this user"})

    async def _run_tool(self, block: dict, user: dict, session: dict, turn: int, emit: Emit, trace: list, pending: list,
                        allowed: bool, user_text: str, taint: dict) -> dict:
        name, args, tid = block["name"], block.get("input"), block["id"]
        started = time.monotonic()
        await emit({"type": "tool_call", "id": tid, "name": name, "input": args})
        entry = {"id": tid, "name": name, "input": args}
        if not allowed:
            ok, content = False, json.dumps({"error": "tool_budget_exhausted"})
            entry.update(ok=False, error="tool_budget_exhausted")
        elif not isinstance(args, dict):
            ok, content = False, json.dumps({"error": "INVALID_JSON: tool input was not a JSON object"})
            entry.update(ok=False, error="invalid_input")
        elif name in MEMORY_TOOL_NAMES and taint["flagged"]:
            ok, content = False, json.dumps({"error": "Memory changes are disabled for this turn because a tool output contained "
                                                      "suspected injected instructions."})
            entry.update(ok=False, error="memory_blocked_after_untrusted_content")
        elif name == "memory_save":
            ok, res = await self._memory_save(user, session, args, user_text)
            content = json.dumps(res, default=str)
            entry.update(ok=ok, error=None if ok else "memory_rejected")
        elif name == "memory_forget":
            ok, res = await self._memory_forget(user, args)
            content = json.dumps(res)
            entry.update(ok=ok, error=None if ok else "memory_forget_failed")
        elif name in WRITE_TOOLS:
            clean = {k: v for k, v in args.items() if k != "actor"}
            action = await self.actions.create(user["user_id"], session["session_id"], name, clean)
            pending.append({"action_id": str(action["action_id"]), "tool": name, "args": clean})
            await emit({"type": "pending_action", "action_id": str(action["action_id"]), "tool": name, "args": clean})
            ok, content = True, json.dumps({"status": "awaiting_user_confirmation", "action_id": str(action["action_id"]),
                                            "note": "Not executed. It runs only if the user confirms in the UI."})
            entry.update(ok=True, pending_action=str(action["action_id"]))
        else:
            outcome = await self.gateway.call(name, args)
            if outcome.envelope.get("injection_flags"):
                taint["flagged"] = True
            if outcome.sources:
                await self.sessions.add_evidence(session["session_id"], turn, outcome.sources)
            ok, content = outcome.ok, wrap_tool_result(name, outcome.envelope)
            entry.update(ok=outcome.ok, error=outcome.error_type, attempts=outcome.attempts,
                         sources=[s["citation"] for s in outcome.sources],
                         injection_flags=outcome.envelope.get("injection_flags", []),
                         warnings=outcome.envelope.get("warnings", []))
        entry["duration_ms"] = int((time.monotonic() - started) * 1000)
        trace.append(entry)
        await emit({"type": "tool_result", **{k: v for k, v in entry.items() if k != "input"}})
        result = {"type": "tool_result", "tool_use_id": tid, "content": content}
        if not ok:
            result["is_error"] = True
        return result

    # ------------------------------------------------------------------ turn
    async def run_turn(self, user: dict, session: dict, text: str, emit: Emit) -> dict:
        sid = session["session_id"]
        turn = await self.sessions.next_turn(sid)
        await self.sessions.add_message(sid, turn, "user", text)
        if turn == 1:
            await self.sessions.set_title(sid, text.strip()[:60] or "New conversation")
        warnings: list[str] = []
        memories = await self._memories(user["user_id"], text, warnings)
        messages = await self._history(session, turn)
        messages.append({"role": "user", "content": render_user_turn(text, memories, session.get("summary", ""))})

        trace: list[dict] = []
        pending: list[dict] = []
        taint = {"flagged": False}  # set once any tool output in this turn carried injection flags
        calls, answer, usage, force_answer, iterations = 0, "", [], False, 0
        guard = StreamGuard(emit)
        on_text = guard.feed

        for iterations in range(1, self.cfg.max_iterations + 1):
            last = force_answer or iterations == self.cfg.max_iterations
            try:
                resp = await self.llm.stream_turn(self.system, messages, self.tools, on_text,
                                                  tool_choice={"type": "none"} if last else None, session_id=str(sid))
            except LLMUnavailable as e:
                await guard.flush()
                answer = "I couldn't reach the language model to finish this request, so I have no verified answer. Please try again."
                warnings.append(str(e))
                break
            await guard.flush()
            usage.append(resp.usage)
            if resp.stop_reason == "refusal":
                answer = "I can't help with that request."
                warnings.append(f"Model declined (category: {resp.refusal_category}).")
                break
            if resp.stop_reason == "pause_turn":
                messages.append({"role": "assistant", "content": resp.content})
                continue
            tool_uses = [b for b in resp.content if b.get("type") == "tool_use"]
            if not tool_uses:
                answer = resp.text
                break
            if resp.stop_reason == "max_tokens":
                answer = resp.text or "The response was cut off before completing; please narrow the question."
                warnings.append("Model output hit max_tokens; tool call discarded.")
                break
            messages.append({"role": "assistant", "content": resp.content})
            remaining = self.cfg.max_tool_calls - calls
            run = lambda i, b: self._run_tool(b, user, session, turn, emit, trace, pending, i < remaining, text, taint)  # noqa: E731
            # enterprise tools first (in parallel), memory tools after, so taint from this batch applies to them too
            order = [i for i, b in enumerate(tool_uses) if b["name"] not in MEMORY_TOOL_NAMES]
            mem = [i for i, b in enumerate(tool_uses) if b["name"] in MEMORY_TOOL_NAMES]
            results: dict[int, dict] = dict(zip(order, await asyncio.gather(*[run(i, tool_uses[i]) for i in order])))
            for i in mem:
                results[i] = await run(i, tool_uses[i])
            calls += len(tool_uses)
            content = [results[i] for i in range(len(tool_uses))]
            if calls >= self.cfg.max_tool_calls or iterations == self.cfg.max_iterations - 1:
                force_answer = True
                content.append({"type": "text", "text": BUDGET_NOTE})
                warnings.append("Tool budget reached for this turn.")
            messages.append({"role": "user", "content": content})

        registry = await self.sessions.evidence(sid)
        checked = verify_answer(answer, registry, tools_used=any(t["name"] not in ("memory_save", "memory_forget") for t in trace))
        final = checked.text
        if guard.redacted or contains_leak(final):
            final = "I can't share internal configuration details."
            warnings.append("Blocked a response that contained internal configuration.")
        meta = {"tool_trace": trace, "citations": checked.verified, "rejected_citations": checked.rejected,
                "warnings": warnings + checked.warnings, "pending_actions": pending, "iterations": iterations, "usage": usage}
        message_id = await self.sessions.add_message(sid, turn, "assistant", final, meta)
        await emit({"type": "done", "message_id": message_id, "turn": turn, "answer": final,
                    **{k: v for k, v in meta.items() if k != "usage"}})
        try:
            fresh = await self.sessions.get(user["user_id"], str(sid))
            if fresh:
                await maybe_summarize(self.sessions, self.llm, fresh, turn, self.cfg.recent_turns, self.cfg.summarize_after_turns)
        except Exception:
            log.exception("summary update failed (non-fatal)")
        return {"message_id": message_id, "turn": turn, "answer": final, **meta}
