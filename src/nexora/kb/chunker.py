"""Section-aware chunking of KB markdown for the vector store.

One chunk per markdown section (plus an "Overview" chunk for the text before the first section).
The KB docs are short, so sections are natural, citable retrieval units:
`doc:<doc_path>#<section>` is the citation key the agent must use.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path

from nexora.kb.aliases import AliasIndex, type_of
from nexora.kb.parser import parse_markdown, title_id_and_name
from nexora.kb.scanner import scan


@dataclass
class Chunk:
    id: str
    doc_path: str
    title: str
    category: str
    section: str
    content: str
    position: int = 0
    entity_ids: list[str] = field(default_factory=list)
    injection_flags: list[str] = field(default_factory=list)

    @property
    def citation(self) -> str:
        return f"doc:{self.doc_path}#{self.section}"

    @property
    def embedding_text(self) -> str:
        return f"{self.title} > {self.section}\n{self.content}"

    @property
    def content_hash(self) -> str:
        return hashlib.sha256(self.embedding_text.encode()).hexdigest()


def _slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")


def chunk_kb(root: Path) -> list[Chunk]:
    root = Path(root)
    idx = AliasIndex.from_catalog(root / "company" / "entity-catalog.md")
    chunks: list[Chunk] = []
    for path in sorted(root.rglob("*.md")):
        rel = str(path.relative_to(root))
        if "/" not in rel:  # the package README is not an enterprise document
            continue
        doc = parse_markdown(path, root)
        own_id, _ = title_id_and_name(doc.title)
        own = [own_id] if type_of(own_id) else []
        parts = ([("Overview", doc.preamble)] if doc.preamble.strip() else []) + [(s.heading, s.body) for s in doc.sections]
        seen: set[str] = set()
        for position, (section, body) in enumerate(parts):
            if not body.strip():
                continue
            cid = f"{rel}#{_slug(section)}"
            n = 2
            while cid in seen:
                cid, n = f"{rel}#{_slug(section)}-{n}", n + 1
            seen.add(cid)
            mentioned = idx.ids_in(f"{doc.title}\n{body}")
            entity_ids = own + [e for e in mentioned if e not in own]
            chunks.append(Chunk(
                id=cid, doc_path=rel, title=doc.title, category=rel.split("/")[0], section=section,
                content=body.strip(), position=position, entity_ids=entity_ids,
                injection_flags=sorted({f.kind for f in scan(body)}),
            ))
    return chunks
