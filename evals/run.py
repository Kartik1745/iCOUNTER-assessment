"""Golden eval set, end-to-end through the running API (spends LLM tokens).

    uv run python -m evals.run                 # all cases
    uv run python -m evals.run --only fu_apollo_pdf_example,hy_pdf_payment_incident
    uv run python -m evals.run --category failure --no-judge

Each case: deterministic checks per turn (tools, required/forbidden content, verified citations, pending actions)
+ an LLM judge on the final answer against the case's reference. Writes evals/reports/report.md and results.json.
"""
from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import json
import time
from collections import defaultdict
from pathlib import Path

import yaml

from evals.checks import check_turn
from evals.client import NexoraClient, clear_faults, set_fault
from evals.judge import judge
from nexora.agent.llm import AnthropicLLM

ROOT = Path(__file__).resolve().parent
REPORTS = ROOT / "reports"


def load_cases() -> list[dict]:
    return [c for f in sorted((ROOT / "cases").glob("*.yaml")) for c in yaml.safe_load(f.read_text())]


async def run_case(case: dict, clients: dict, llm: AnthropicLLM | None) -> dict:
    user = case.get("user", "alice")
    cli = clients[user]
    if case.get("fresh_memory", True):  # cases are independent: no memory carried over from earlier cases
        cli.clear_memories()
    for f in case.get("faults", []):
        set_fault(f["tool"], f["mode"])
    turns, fails, started = [], [], time.monotonic()
    try:
        session = cli.new_session()
        for t in case["turns"]:
            if t.get("new_session"):
                session = cli.new_session()
            t0 = time.monotonic()
            done = cli.chat(session, t["message"])
            turn_fails = check_turn(t.get("expect", {}), done)
            fails += [f"turn {len(turns) + 1}: {x}" for x in turn_fails]
            turns.append({"message": t["message"], "answer": done.get("answer", ""), "tools": [x["name"] for x in done.get("tool_trace", [])],
                          "tool_errors": [x.get("error") for x in done.get("tool_trace", []) if not x.get("ok")],
                          "citations": done.get("citations", []), "warnings": done.get("warnings", []),
                          "pending_actions": done.get("pending_actions", []), "seconds": round(time.monotonic() - t0, 1),
                          "failures": turn_fails, "trace": done.get("tool_trace", [])})
    finally:
        if case.get("faults"):
            clear_faults()
    if case.get("check_memory_empty_after") and cli.memories():
        fails.append(f"memory not forgotten: {[m['content'] for m in cli.memories()]}")
    if case.get("isolation_check"):
        other = clients["bob"]
        if other.get(f"/api/sessions/{session}").status_code != 404:
            fails.append("bob could read alice's session")
        if any("Search Service" in m["content"] for m in other.memories()):
            fails.append("alice's memory visible to bob")
    verdict = None
    if llm and case.get("reference") and turns:
        verdict = await judge(llm, [t["message"] for t in turns], turns[-1]["answer"], case["reference"], turns[-1]["trace"],
                              turns[-1]["citations"])
        if verdict["verdict"] != "pass":
            fails.append(f"judge: {verdict['reason']}")
    for t in turns:
        t.pop("trace")
    return {"id": case["id"], "category": case["category"], "passed": not fails, "failures": fails, "judge": verdict,
            "turns": turns, "seconds": round(time.monotonic() - started, 1)}


def write_report(results: list[dict], name: str = "report") -> Path:
    REPORTS.mkdir(exist_ok=True)
    (REPORTS / f"{name.replace('report', 'results')}.json").write_text(json.dumps(results, indent=2))
    by_cat = defaultdict(list)
    for r in results:
        by_cat[r["category"]].append(r)
    total = sum(r["passed"] for r in results)
    lines = [f"# Eval report — {dt.datetime.now():%Y-%m-%d %H:%M}", "",
             f"**{total}/{len(results)} cases passed** ({100 * total / max(1, len(results)):.0f}%).", "",
             "| Category | Passed | Cases |", "|---|---|---|"]
    lines += [f"| {c} | {sum(r['passed'] for r in rs)}/{len(rs)} | {', '.join(r['id'] for r in rs)} |" for c, rs in sorted(by_cat.items())]
    lines += ["", "## Cases", ""]
    for r in results:
        lines.append(f"### {'✅' if r['passed'] else '❌'} {r['id']} ({r['category']}, {r['seconds']}s)")
        for f in r["failures"]:
            lines.append(f"- FAIL: {f}")
        if r["judge"]:
            lines.append(f"- Judge: {r['judge']['verdict']} ({r['judge'].get('score')}) — {r['judge'].get('reason')}")
        for i, t in enumerate(r["turns"], 1):
            lines.append(f"- **Turn {i}:** {t['message']}")
            lines.append(f"  - Tools: {', '.join(t['tools']) or 'none'}" + (f" · errors: {t['tool_errors']}" if t["tool_errors"] else ""))
            lines.append(f"  - Answer: {t['answer'][:600].replace(chr(10), ' ')}{'…' if len(t['answer']) > 600 else ''}")
        lines.append("")
    path = REPORTS / f"{name}.md"
    path.write_text("\n".join(lines))
    return path


async def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--only", help="comma-separated case ids")
    p.add_argument("--category")
    p.add_argument("--no-judge", action="store_true")
    p.add_argument("--report-name", default="report", help="report file stem (e.g. for targeted re-runs)")
    a = p.parse_args()
    cases = load_cases()
    if a.only:
        cases = [c for c in cases if c["id"] in a.only.split(",")]
    if a.category:
        cases = [c for c in cases if c["category"] == a.category]
    clients = {u: NexoraClient(u) for u in ("alice", "bob")}
    llm = None if a.no_judge else AnthropicLLM()
    results = []
    for c in cases:
        r = await run_case(c, clients, llm)
        print(f"{'PASS' if r['passed'] else 'FAIL'} {r['id']:40s} {r['seconds']:6.1f}s {'; '.join(r['failures'])[:160]}")
        results.append(r)
    print(f"\n{sum(r['passed'] for r in results)}/{len(results)} passed -> {write_report(results, a.report_name)}")


if __name__ == "__main__":
    asyncio.run(main())
