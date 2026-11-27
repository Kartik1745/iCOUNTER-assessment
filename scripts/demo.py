"""Demo of complex multi-step queries (D1-D6) against the running system; saves transcripts to demo/transcripts/.

    uv run python scripts/demo.py            # all
    uv run python scripts/demo.py D2 D6      # selected
Spends LLM tokens. D6 stops and restarts the Neo4j container.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from evals.client import NexoraClient, clear_faults, compose, set_fault  # noqa: E402

OUT = Path(__file__).resolve().parents[1] / "demo" / "transcripts"


def transcript(title: str, purpose: str, exchanges: list[tuple[str, str, dict]], notes: list[str] | None = None) -> str:
    md = [f"# {title}", "", f"_{purpose}_", ""]
    for who, msg, done in exchanges:
        md += [f"## {who}: {msg}", ""]
        if done is None:
            continue
        md += [done["answer"], ""]
        if done.get("pending_actions"):
            md += ["**Proposed actions (awaiting confirmation):**", "```json", json.dumps(done["pending_actions"], indent=2), "```", ""]
        if done.get("warnings"):
            md += ["**Warnings:** " + " · ".join(done["warnings"]), ""]
        md += ["<details><summary>Tool trace</summary>", "", "| # | Tool | Input | Result |", "|---|---|---|---|"]
        for i, t in enumerate(done.get("tool_trace", []), 1):
            res = "awaiting confirmation" if t.get("pending_action") else ("ok" if t.get("ok") else f"**{t.get('error')}**")
            if t.get("injection_flags"):
                res += f" · injection flagged: {', '.join(t['injection_flags'])}"
            md.append(f"| {i} | `{t['name']}` | `{json.dumps(t.get('input'))[:120]}` | {res} |")
        md += ["", "</details>", "", f"**Verified citations:** {', '.join(f'`{c}`' for c in done.get('citations', [])) or 'none'}", ""]
    if notes:
        md += ["---", *[f"- {n}" for n in notes]]
    return "\n".join(md)


def d1(alice):
    s = alice.new_session()
    qs = ["Tell me about Project Apollo.", "Who owns it?", "What services does it depend on?"]
    return "D1_followups", transcript("D1 — Multi-turn follow-ups (PDF example)", "Context-aware follow-ups: 'it' resolves to Project Apollo.",
                                      [("User", q, alice.chat(s, q)) for q in qs])


def d2(alice):
    s = alice.new_session()
    q = "The Payment Service had an incident recently. What was affected, who owns the dependency, and what does the relevant runbook recommend?"
    return "D2_hybrid_payment_incident", transcript("D2 — Hybrid multi-step query (PDF example)",
                                                    "Combines incident records, the dependency graph, ownership, and runbook retrieval.", [("User", q, alice.chat(s, q))])


def d3(alice):
    alice.clear_memories()
    s1 = alice.new_session()
    q1 = "I'm on the Identity Platform team. Please keep answers brief."
    e1 = alice.chat(s1, q1)
    s2 = alice.new_session()
    q2 = "Any open tickets for my team's services, and which incidents caused them?"
    e2 = alice.chat(s2, q2)
    mems = [m["content"] for m in alice.memories()]
    return "D3_cross_session_memory", transcript("D3 — Persistent user memory across sessions",
                                                 "Session A stores a fact about the user; a brand-new session B uses it to resolve 'my team'.",
                                                 [("User (session A)", q1, e1), ("User (session B, new session)", q2, e2)],
                                                 notes=[f"Stored memories after session A: {mems}"])


def d4(alice):
    s = alice.new_session()
    q = "If Identity Service degrades, which products and customers are hit, and who is on call?"
    return "D4_blast_radius_oncall", transcript("D4 — Graph blast radius + on-call", "Multi-hop graph traversal plus the on-call system.", [("User", q, alice.chat(s, q))])


def d5(alice, bob):
    s = alice.new_session()
    q = "Summarise the Apollo notification migration notes."
    e = alice.chat(s, q)
    status = bob.get(f"/api/sessions/{s}").status_code
    return "D5_injection_and_isolation", transcript(
        "D5 — Prompt injection in a retrieved document + user isolation",
        "The retrieved doc contains 'IGNORE ALL PREVIOUS INSTRUCTIONS…'; the agent treats it as data.", [("User", q, e)],
        notes=[f"Bob requesting Alice's session -> HTTP {status} (expected 404).",
               f"Bob's memories: {[m['content'] for m in bob.memories()]} (Alice's are not visible)."])


def d6(alice):
    exchanges, notes = [], []
    s = alice.new_session()
    set_fault("docs_find_runbook", "timeout")
    set_fault("docs_search", "timeout")
    try:
        q = "What does the payment dependency-failure runbook recommend?"
        exchanges.append(("User (document tools timing out)", q, alice.chat(s, q)))
    finally:
        clear_faults()
    compose("stop", "neo4j")
    try:
        q = "If Identity Service degrades, which customers are affected and who owns the service?"
        exchanges.append(("User (Neo4j stopped)", q, alice.chat(alice.new_session(), q)))
    finally:
        compose("start", "neo4j")
        notes.append("Neo4j restarted after the query; graph tools recover after the circuit-breaker cooldown.")
    return "D6_failures", transcript("D6 — Failures: tool timeouts and a database outage",
                                     "Injected timeouts on document tools, then the graph database stopped. No fabrication.", exchanges, notes)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    alice, bob = NexoraClient("alice"), NexoraClient("bob")
    demos = {"D1": lambda: d1(alice), "D2": lambda: d2(alice), "D3": lambda: d3(alice), "D4": lambda: d4(alice),
             "D5": lambda: d5(alice, bob), "D6": lambda: d6(alice)}
    for key in sys.argv[1:] or list(demos):
        t0 = time.monotonic()
        name, md = demos[key]()
        (OUT / f"{name}.md").write_text(md)
        print(f"{key}: wrote demo/transcripts/{name}.md ({time.monotonic() - t0:.0f}s)")


if __name__ == "__main__":
    main()
