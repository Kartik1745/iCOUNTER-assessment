"""Entity alias index built from company/entity-catalog.md.

Resolves names that appear in KB prose ("Payment Service", "Apollo", "SRE") to canonical
IDs ("SVC-PAY", "PROJ-APOLLO", "TEAM-SRE"). Matching is case-sensitive, longest-alias-first,
non-overlapping, and treats hyphens as part of a word so "SRE" never matches inside
"SRE-PRIMARY" or "TEAM-SRE".
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

PREFIX_TYPES = {
    "TEAM-": "Team",
    "SVC-": "Service",
    "PROD-": "Product",
    "PROJ-": "Project",
    "CUST-": "Customer",
    "INC-": "Incident",
}

# Short forms used in KB prose that are not in the catalog. Kept minimal and explicit.
EXTRA_ALIASES = {
    "SRE": "TEAM-SRE",
    "Site Reliability Engineering": "TEAM-SRE",
    "Profile Service": "SVC-CUST",
    "Apollo": "PROJ-APOLLO",
    "Orion": "PROJ-ORION",
    "Atlas": "PROJ-ATLAS",
    "Mercury": "PROJ-MERCURY",
    "Northstar": "CUST-NORTHSTAR",
    "BluePeak": "CUST-BLUEPEAK",
    "GreenLeaf": "CUST-GREENLEAF",
    "Redwood": "CUST-REDWOOD",
}


def type_of(entity_id: str) -> str | None:
    for prefix, typ in PREFIX_TYPES.items():
        if entity_id.startswith(prefix):
            return typ
    return None


@dataclass(frozen=True)
class Mention:
    start: int
    end: int
    entity_id: str
    text: str


@dataclass
class AliasIndex:
    entity_names: dict[str, str]  # id -> canonical name
    aliases: dict[str, str] = field(default_factory=dict)  # alias -> id
    _pattern: re.Pattern | None = None

    @classmethod
    def from_catalog(cls, catalog_path: Path) -> "AliasIndex":
        names: dict[str, str] = {}
        for line in catalog_path.read_text().splitlines():
            m = re.match(r"^- ([A-Z]+-[A-Z0-9]+): (.+)$", line.strip())
            if m:
                names[m.group(1)] = m.group(2).strip()
        idx = cls(entity_names=names)
        for eid, name in names.items():
            idx.aliases[eid] = eid
            idx.aliases[name] = eid
        idx.aliases.update(EXTRA_ALIASES)
        idx._compile()
        return idx

    def _compile(self) -> None:
        ordered = sorted(self.aliases, key=len, reverse=True)
        alternation = "|".join(re.escape(a) for a in ordered)
        self._pattern = re.compile(rf"(?<![\w-])(?:{alternation})(?![\w-])")

    def find(self, text: str) -> list[Mention]:
        assert self._pattern is not None
        return [Mention(m.start(), m.end(), self.aliases[m.group(0)], m.group(0)) for m in self._pattern.finditer(text)]

    def ids_in(self, text: str, types: set[str] | None = None) -> list[str]:
        """Unique entity IDs mentioned in text, in order of first appearance."""
        seen: list[str] = []
        for m in self.find(text):
            if m.entity_id not in seen and (types is None or type_of(m.entity_id) in types):
                seen.append(m.entity_id)
        return seen

    @staticmethod
    def type_of(entity_id: str) -> str | None:
        return type_of(entity_id)
