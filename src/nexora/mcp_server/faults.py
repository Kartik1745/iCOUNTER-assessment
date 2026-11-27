"""Test-only fault injection for MCP tools (enabled with ENABLE_FAULT_INJECTION=true).

Modes, per tool name or "*" for every tool:
  timeout   - sleep far past the agent's per-call timeout
  error     - return an error envelope (simulated upstream failure)
  malformed - return a payload that is not a valid envelope
  empty     - return ok with no data
"""
from __future__ import annotations

from dataclasses import dataclass, field

MODES = {"timeout", "error", "malformed", "empty"}


@dataclass
class FaultRegistry:
    timeout_sleep_s: float = 60.0
    modes: dict[str, str] = field(default_factory=dict)

    def set(self, tool: str, mode: str) -> None:
        if mode not in MODES:
            raise ValueError(f"unknown fault mode {mode!r}; expected one of {sorted(MODES)}")
        self.modes[tool] = mode

    def clear(self, tool: str | None = None) -> None:
        if tool is None:
            self.modes.clear()
        else:
            self.modes.pop(tool, None)

    def get(self, tool: str) -> str | None:
        return self.modes.get(tool) or self.modes.get("*")
