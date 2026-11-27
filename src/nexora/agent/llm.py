"""Claude client wrapper, served through OpenRouter.

Transport: the official `anthropic` SDK pointed at OpenRouter's Anthropic-compatible Messages endpoint
(base_url=https://openrouter.ai/api, OpenRouter key sent as `Authorization: Bearer`). Request shapes stay the
Anthropic Messages format (tool_use / tool_result / thinking blocks), so the agent loop is provider-agnostic.

Main agent: anthropic/claude-sonnet-5.5 (Opus 5.5 is a drop-in via AGENT_MODEL), adaptive thinking, explicit effort=medium,
streaming, prompt caching on the frozen system prompt. Auxiliary work (rolling summaries, eval judge):
anthropic/claude-haiku-5.5 at low effort. `x-session-id` keeps a conversation's requests on the same upstream
provider (OpenRouter's sticky routing for prompt caching and thinking-block replay within a turn).

Not used, because OpenRouter does not support them in this form: Anthropic's server-side refusal fallback beta
(OpenRouter's `fallbacks` is its own model routing) and `eager_input_streaming`. Refusals are handled via stop_reason.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Awaitable, Callable

import anthropic

from nexora.config import settings

log = logging.getLogger("nexora.llm")


class LLMUnavailable(Exception):
    pass


@dataclass
class LLMResponse:
    stop_reason: str | None
    content: list[dict]
    usage: dict = field(default_factory=dict)
    model: str = ""
    refusal_category: str | None = None

    @property
    def text(self) -> str:
        return "".join(b.get("text", "") for b in self.content if b.get("type") == "text")


def make_client() -> anthropic.AsyncAnthropic:
    s = settings()
    if not s.openrouter_api_key:
        raise LLMUnavailable("OPENROUTER_API_KEY is not set (add it to .env).")
    return anthropic.AsyncAnthropic(base_url=s.llm_base_url, auth_token=s.openrouter_api_key, api_key=None,
                                    max_retries=2)  # SDK retries 408/409/429/5xx/connection errors


def _map_error(e: Exception) -> LLMUnavailable:
    if isinstance(e, anthropic.AuthenticationError):
        return LLMUnavailable("LLM provider rejected the credentials (check OPENROUTER_API_KEY).")
    if isinstance(e, anthropic.RateLimitError):
        return LLMUnavailable("LLM provider rate limit reached.")
    if isinstance(e, anthropic.BadRequestError):
        log.error("bad request to LLM: %s", e.message)
        return LLMUnavailable("The model request was rejected.")
    if isinstance(e, anthropic.APIStatusError):
        return LLMUnavailable(f"LLM provider error ({e.status_code}).")
    return LLMUnavailable("Could not reach the LLM provider.")


class AnthropicLLM:
    def __init__(self, client: anthropic.AsyncAnthropic | None = None):
        self._client = client
        self.s = settings()

    @property
    def client(self) -> anthropic.AsyncAnthropic:
        if self._client is None:
            self._client = make_client()
        return self._client

    async def stream_turn(self, system: str, messages: list[dict], tools: list[dict],
                          on_text: Callable[[str], Awaitable[None]], tool_choice: dict | None = None,
                          session_id: str | None = None) -> LLMResponse:
        kwargs = dict(
            model=self.s.agent_model,
            max_tokens=self.s.max_tokens,
            system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
            messages=messages,
            tools=tools,
            thinking={"type": "adaptive"},
            output_config={"effort": self.s.agent_effort},
        )
        if tool_choice:
            kwargs["tool_choice"] = tool_choice
        if session_id:
            kwargs["extra_headers"] = {"x-session-id": session_id}
        try:
            async with self.client.messages.stream(**kwargs) as stream:
                async for event in stream:
                    if event.type == "text":
                        await on_text(event.text)
                msg = await stream.get_final_message()
        except anthropic.APIError as e:
            raise _map_error(e) from e
        category = getattr(getattr(msg, "stop_details", None), "category", None) if msg.stop_reason == "refusal" else None
        return LLMResponse(msg.stop_reason, [b.to_dict() for b in msg.content], msg.usage.to_dict(), msg.model, category)

    async def complete(self, system: str, prompt: str, max_tokens: int = 2000) -> str:
        try:
            msg = await self.client.messages.create(
                model=self.s.aux_model, max_tokens=max_tokens, system=system,
                messages=[{"role": "user", "content": prompt}], output_config={"effort": "low"})
        except anthropic.APIError as e:
            raise _map_error(e) from e
        if msg.stop_reason == "refusal":
            raise LLMUnavailable("Auxiliary model declined the request.")
        return "".join(b.text for b in msg.content if b.type == "text")
