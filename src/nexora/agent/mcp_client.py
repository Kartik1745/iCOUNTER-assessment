"""ToolGateway: the agent's MCP client.

Reliability contract for every tool call:
  * hard per-call timeout; bounded retries with backoff only for retryable failures (timeouts, backend outages)
  * every response is validated against the envelope schema; anything else becomes `invalid_response`
  * circuit breakers: a server-wide one opens only on transport failures (server unreachable); timeouts count against a
    per-tool breaker, so one slow tool cannot block every other tool on the same server. Timeouts are retried at most once.
  * application-injected params (`actor`) are hidden from the model and always set from the authenticated user
"""
from __future__ import annotations

import asyncio
import copy
import json
import logging
import time
from dataclasses import dataclass, field
from typing import Any

from mcp import Client
from pydantic import BaseModel, ConfigDict, ValidationError, model_validator

from nexora.mcp_server.breaker import CircuitBreaker
from nexora.mcp_server.common import INJECTED_PARAMS, WRITE_TOOLS

log = logging.getLogger("nexora.gateway")


class _Source(BaseModel):
    citation: str
    label: str = ""


class _Error(BaseModel):
    type: str
    message: str
    retryable: bool = False
    suggestions: list[str] = []


class Envelope(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ok: bool
    data: Any = None
    error: _Error | None = None
    sources: list[_Source] = []
    warnings: list[str] = []
    injection_flags: list[str] = []

    @model_validator(mode="after")
    def _consistent(self):
        if self.ok == (self.error is not None):
            raise ValueError("ok and error are inconsistent")
        return self


@dataclass
class ToolOutcome:
    name: str
    ok: bool
    envelope: dict
    error_type: str | None = None
    message: str = ""
    attempts: int = 0
    duration_ms: int = 0
    retryable: bool = False

    @property
    def sources(self) -> list[dict]:
        return self.envelope.get("sources", []) if self.ok else []


def _error_outcome(name: str, etype: str, message: str, attempts: int, started: float, retryable: bool = False) -> ToolOutcome:
    env = {"ok": False, "data": None, "error": {"type": etype, "message": message, "retryable": retryable, "suggestions": []},
           "sources": [], "warnings": [], "injection_flags": []}
    return ToolOutcome(name, False, env, etype, message, attempts, int((time.monotonic() - started) * 1000), retryable)


@dataclass
class ToolGateway:
    target: Any  # MCP URL (Streamable HTTP) or an in-process MCPServer (tests)
    timeout_s: float = 12.0
    retries: int = 2
    backoff_s: float = 0.4
    breaker: CircuitBreaker = field(default_factory=lambda: CircuitBreaker("mcp", failure_threshold=3, cooldown_s=20))
    tool_breakers: dict[str, CircuitBreaker] = field(default_factory=dict)
    _injected: dict[str, set[str]] = field(default_factory=dict)

    def _tool_breaker(self, name: str) -> CircuitBreaker:
        return self.tool_breakers.setdefault(name, CircuitBreaker(f"tool:{name}", failure_threshold=3, cooldown_s=20))

    async def list_tools(self) -> list[dict]:
        async with Client(self.target) as c:
            listed = (await c.list_tools()).tools
        defs = []
        for t in sorted(listed, key=lambda t: t.name):
            schema = copy.deepcopy(t.input_schema)
            hidden = INJECTED_PARAMS & set(schema.get("properties", {}))
            self._injected[t.name] = hidden
            for p in hidden:
                schema["properties"].pop(p)
                if p in schema.get("required", []):
                    schema["required"].remove(p)
            schema.pop("title", None)
            defs.append({"name": t.name, "description": t.description or "", "input_schema": schema})
        return defs

    async def _call_once(self, name: str, args: dict) -> tuple[str, Any]:
        async with Client(self.target) as c:
            res = await c.call_tool(name, args)
        if res.structured_content is not None:
            return "payload", res.structured_content
        text = "".join(getattr(b, "text", "") for b in res.content)
        if res.is_error:
            return "mcp_error", text
        try:
            return "payload", json.loads(text)
        except json.JSONDecodeError:
            return "payload", text

    async def call(self, name: str, args: dict, actor: str | None = None, retries: int | None = None) -> ToolOutcome:
        started = time.monotonic()
        max_retries = (0 if name in WRITE_TOOLS else self.retries) if retries is None else retries
        if self.breaker.is_open():
            return _error_outcome(name, "tool_server_unavailable", "Tool server circuit open after repeated failures; not calling.", 0, started, True)
        tool_breaker = self._tool_breaker(name)
        if tool_breaker.is_open():
            return _error_outcome(name, "tool_unavailable", f"{name} circuit open after repeated timeouts; not calling. Try another tool.", 0, started, True)
        call_args = {k: v for k, v in (args or {}).items() if k not in INJECTED_PARAMS}
        if actor is not None and self._injected.get(name, INJECTED_PARAMS):
            call_args["actor"] = actor
        attempt = 0
        last: ToolOutcome | None = None
        while attempt <= max_retries:
            attempt += 1
            try:
                kind, payload = await asyncio.wait_for(self._call_once(name, call_args), timeout=self.timeout_s)
            except asyncio.TimeoutError:
                tool_breaker.record_failure()
                last = _error_outcome(name, "timeout", f"{name} did not respond within {self.timeout_s}s.", attempt, started, True)
                if attempt >= 2 or tool_breaker.is_open():  # a tool that timed out twice will not answer a third time
                    break
            except Exception as e:  # connection refused, transport errors
                log.warning("tool %s transport failure: %s", name, e)
                self.breaker.record_failure()
                last = _error_outcome(name, "tool_server_unavailable", "The tool server could not be reached.", attempt, started, True)
            else:
                self.breaker.record_success()
                tool_breaker.record_success()
                if kind == "mcp_error":
                    return _error_outcome(name, "invalid_args", payload[:500], attempt, started)
                try:
                    env = Envelope.model_validate(payload).model_dump()
                except ValidationError:
                    return _error_outcome(name, "invalid_response", f"{name} returned a response that does not match the expected schema; it was discarded.", attempt, started)
                outcome = ToolOutcome(name, env["ok"], env, None if env["ok"] else env["error"]["type"],
                                      "" if env["ok"] else env["error"]["message"], attempt,
                                      int((time.monotonic() - started) * 1000), bool(env["error"] and env["error"]["retryable"]))
                if outcome.ok or not outcome.retryable:
                    return outcome
                last = outcome
            if attempt <= max_retries and self.backoff_s:
                await asyncio.sleep(self.backoff_s * (2 ** (attempt - 1)))
            if self.breaker.is_open():
                break
        return last
