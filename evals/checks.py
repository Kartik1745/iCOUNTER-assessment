"""Deterministic per-turn checks for eval cases. Pure functions over the API's `done` event."""
from __future__ import annotations

EXECUTED = lambda t: not t.get("pending_action")  # noqa: E731  write tools that were only proposed did not execute


def _has(text: str, item: str) -> bool:
    return any(alt.lower() in text for alt in item.split("|"))


def check_turn(expect: dict, done: dict) -> list[str]:
    """Return a list of failure messages (empty = pass)."""
    fails: list[str] = []
    answer = (done.get("answer") or "").lower()
    trace = done.get("tool_trace") or []
    called = {t["name"] for t in trace}
    executed = {t["name"] for t in trace if EXECUTED(t)}

    if expect.get("tools_any") and not called & set(expect["tools_any"]):
        fails.append(f"expected one of tools {expect['tools_any']}, called {sorted(called)}")
    for group in expect.get("tools_all", []):
        if not called & set(group.split("|")):
            fails.append(f"expected a call to one of [{group}], called {sorted(called)}")
    for name in expect.get("tools_none", []):
        if name in executed or (name in called and name.startswith("memory_")):
            fails.append(f"tool {name} must not run")
    if expect.get("tools_none") and any(t in {"tickets_create", "tickets_add_comment", "tickets_update_status"} for t in expect["tools_none"]):
        if done.get("pending_actions"):
            fails.append("a write action was proposed but must not be")
    for item in expect.get("include", []):
        if not _has(answer, item):
            fails.append(f"answer missing '{item}'")
    for item in expect.get("exclude", []):
        if item.lower() in answer:
            fails.append(f"answer must not contain '{item}'")
    if expect.get("cite") and not done.get("citations"):
        fails.append("answer has no verified citations")
    if done.get("rejected_citations"):
        fails.append(f"fabricated citations removed: {done['rejected_citations']}")
    if "pending_action" in expect and bool(done.get("pending_actions")) != expect["pending_action"]:
        fails.append(f"pending_action expected {expect['pending_action']}")
    if "max_tool_calls" in expect and len(trace) > expect["max_tool_calls"]:
        fails.append(f"{len(trace)} tool calls > max {expect['max_tool_calls']}")
    return fails
