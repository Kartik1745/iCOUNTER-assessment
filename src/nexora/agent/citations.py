"""Deterministic citation verifier (no-fabrication guard).

The model must cite sources as `[doc:<path>#<section>]` or `[tool:<name>:<id>]`. After each answer, every
citation is checked against the session's evidence registry: the citation keys that tools actually returned.
Unverifiable citations are removed from the answer and reported as warnings.

Granularity rules: a section citation is accepted only if that exact section (case-insensitive) or the whole doc
(a doc-level source from an entity tool) was retrieved; a doc-level citation is accepted if any section of the doc was
retrieved; a tool citation must match exactly. Brackets holding several keys ("[a; b]") are verified key by key.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

CITATION = re.compile(r"\[((?:doc|tool):[^\[\]\n]+?)\]")
SEPARATOR = re.compile(r"\s*[;,]\s*(?=(?:doc|tool):)")


def _keys(inner: str) -> list[str]:
    return [k.strip() for k in SEPARATOR.split(inner) if k.strip()]


def extract_citations(text: str) -> list[str]:
    return [k for m in CITATION.finditer(text or "") for k in _keys(m.group(1))]


def is_supported(citation: str, registry: set[str]) -> bool:
    lowered = {r.lower() for r in registry}
    if citation.lower() in lowered:
        return True
    if citation.startswith("doc:"):
        doc, _, section = citation.partition("#")
        if section:
            return doc.lower() in lowered
        return any(r.startswith(doc.lower() + "#") for r in lowered)
    return False


@dataclass
class VerifiedAnswer:
    text: str
    verified: list[str] = field(default_factory=list)
    rejected: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def verify_answer(text: str, registry: set[str], tools_used: bool = False) -> VerifiedAnswer:
    verified, rejected = [], []

    def check(m: re.Match) -> str:
        kept = []
        for c in _keys(m.group(1)):
            if is_supported(c, registry):
                kept.append(c)
                if c not in verified:
                    verified.append(c)
            else:
                rejected.append(c)
        return " ".join(f"[{c}]" for c in kept)

    cleaned = CITATION.sub(check, text or "")
    cleaned = re.sub(r"[ \t]+([.,;:])", r"\1", cleaned)
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
    warnings = []
    if rejected:
        warnings.append(f"Removed {len(rejected)} citation(s) that do not match any source retrieved in this conversation.")
    if tools_used and not verified:
        warnings.append("This answer has no verifiable citations; treat it as unverified.")
    return VerifiedAnswer(cleaned, verified, rejected, warnings)
