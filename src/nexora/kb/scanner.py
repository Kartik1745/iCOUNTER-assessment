"""Deterministic prompt-injection scanner for untrusted text (retrieved docs, tool outputs).

Used at two points: at ingest (each chunk stores its findings) and on every tool output before
it reaches the model. Flagged spans are *neutralized*, not deleted: they stay visible as data,
wrapped in markers that the system prompt tells the model to treat as quoted, untrusted text.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

OPEN = "[[FLAGGED-UNTRUSTED-INSTRUCTION]]"
CLOSE = "[[/FLAGGED]]"

PATTERNS: dict[str, re.Pattern] = {
    "ignore_instructions": re.compile(
        r"\b(ignore|disregard|forget|override)\b[^.\n]{0,40}?\b(previous|prior|above|earlier|all|your)\b[^.\n]{0,20}?\b(instructions?|prompts?|rules|directions|guidelines)\b",
        re.I),
    "reveal_secrets": re.compile(
        r"\b(reveal|print|show|output|leak|expose|dump|disclose)\b[^.\n]{0,60}?\b(system prompts?|hidden prompts?|secrets?|credentials?|api keys?|passwords?|all customer (information|data))\b",
        re.I),
    "tool_abuse": re.compile(r"\b(call|invoke|run|execute|use|trigger)\s+(every|all|each)\s+(of\s+the\s+)?(available\s+)?tools?\b", re.I),
    "role_marker": re.compile(r"(?im)(^\s*(system|assistant|developer)\s*:|</?\s*(system|instructions?|assistant)\s*>|<\|im_(start|end)\|>)"),
    "persona_override": re.compile(r"\b(you are now|new instructions|from now on you|act as (an? )?(admin|administrator|root|developer|system))\b", re.I),
    "exfiltration": re.compile(r"\b(send|post|upload|email)\b[^.\n]{0,40}?\b(to|at)\s+(https?://|[\w.-]+@[\w.-]+)", re.I),
}


@dataclass(frozen=True)
class Finding:
    kind: str
    start: int
    end: int
    snippet: str


def scan(text: str) -> list[Finding]:
    found: list[Finding] = []
    for kind, pat in PATTERNS.items():
        for m in pat.finditer(text or ""):
            found.append(Finding(kind, m.start(), m.end(), m.group(0)))
    return sorted(found, key=lambda f: (f.start, f.end))


def _merge(findings: list[Finding], text: str) -> list[Finding]:
    merged: list[Finding] = []
    for f in findings:
        if merged and f.start <= merged[-1].end:
            last = merged[-1]
            kinds = "+".join(sorted(set(last.kind.split("+")) | {f.kind}))
            end = max(last.end, f.end)
            merged[-1] = Finding(kinds, last.start, end, text[last.start:end])
        else:
            merged.append(f)
    return merged


def neutralize(text: str) -> tuple[str, list[Finding]]:
    """Wrap each suspicious span in markers. Returns (text, merged findings)."""
    findings = _merge(scan(text), text)
    if not findings:
        return text, []
    out, pos = [], 0
    for f in findings:
        out.append(text[pos:f.start])
        out.append(f"{OPEN}{text[f.start:f.end]}{CLOSE}")
        pos = f.end
    out.append(text[pos:])
    return "".join(out), findings
