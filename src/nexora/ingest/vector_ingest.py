"""Ingestion pipeline for RAG: chunk KB -> scan for injection -> embed locally -> upsert into pgvector.

Idempotent: chunks are keyed by `chunk_id`; unchanged chunks (same content_hash) are not re-embedded,
and chunks that no longer exist in the KB are deleted.
"""
from __future__ import annotations

from pathlib import Path

from nexora.embeddings import embed_passages
from nexora.kb.chunker import chunk_kb


def ingest_vectors(conn, kb_dir: Path) -> dict[str, int]:
    chunks = chunk_kb(kb_dir)
    existing = {r["chunk_id"]: r["content_hash"] for r in conn.execute("SELECT chunk_id, content_hash FROM doc_chunks").fetchall()}
    todo = [c for c in chunks if existing.get(c.id) != c.content_hash]
    vectors = embed_passages([c.embedding_text for c in todo]) if todo else []
    with conn.transaction():
        for c, vec in zip(todo, vectors):
            conn.execute(
                """INSERT INTO doc_chunks (chunk_id, doc_path, title, category, section, position, content, entity_ids,
                                           injection_flags, content_hash, embedding)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                   ON CONFLICT (chunk_id) DO UPDATE SET doc_path=EXCLUDED.doc_path, title=EXCLUDED.title,
                     category=EXCLUDED.category, section=EXCLUDED.section, position=EXCLUDED.position, content=EXCLUDED.content,
                     entity_ids=EXCLUDED.entity_ids, injection_flags=EXCLUDED.injection_flags,
                     content_hash=EXCLUDED.content_hash, embedding=EXCLUDED.embedding""",
                (c.id, c.doc_path, c.title, c.category, c.section, c.position, c.content, c.entity_ids,
                 c.injection_flags, c.content_hash, vec),
            )
        stale = set(existing) - {c.id for c in chunks}
        if stale:
            conn.execute("DELETE FROM doc_chunks WHERE chunk_id = ANY(%s)", (list(stale),))
    return {"chunks": len(chunks), "embedded": len(todo), "deleted": len(stale),
            "docs": len({c.doc_path for c in chunks}), "flagged": sum(1 for c in chunks if c.injection_flags)}
