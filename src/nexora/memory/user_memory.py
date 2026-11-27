"""Persistent per-user memory (cross-session), stored in Postgres with pgvector embeddings.

  store     : model-invoked `memory_save` (only facts the user stated; see agent/loop.py evidence check)
  update    : a near-duplicate (cosine >= dedupe threshold, same user) is updated in place instead of inserted
  retrieve  : all `profile`/`preference` memories (few, always relevant) + top-k semantically relevant `fact`s
  isolate   : every query filters on user_id, which comes from the verified login token, never from the model
"""
from __future__ import annotations

from nexora.config import settings
from nexora.db.postgres import query as pg_query
from nexora.embeddings import aembed_passage, aembed_query

KINDS = ("profile", "preference", "fact")


class UserMemoryStore:
    def __init__(self, pool, embed_passage=aembed_passage, embed_query=aembed_query):
        self.pool = pool
        self.embed_passage, self.embed_query = embed_passage, embed_query
        s = settings()
        self.top_k, self.dedupe = s.memory_top_k, s.memory_dedupe_threshold

    async def _q(self, sql: str, params=()) -> list[dict]:
        return await pg_query(self.pool, sql, params)

    async def save(self, user_id: str, kind: str, content: str, session_id=None) -> dict:
        if kind not in KINDS:
            raise ValueError(f"kind must be one of {KINDS}")
        vec = await self.embed_passage(content)
        near = await self._q("SELECT memory_id, content, 1 - (embedding <=> %s) AS sim FROM user_memories WHERE user_id = %s "
                             "ORDER BY embedding <=> %s LIMIT 1", (vec, user_id, vec))
        if near and near[0]["sim"] >= self.dedupe:
            await self._q("UPDATE user_memories SET content = %s, kind = %s, embedding = %s, updated_at = now(), source_session_id = %s "
                          "WHERE memory_id = %s AND user_id = %s", (content, kind, vec, session_id, near[0]["memory_id"], user_id))
            return {"memory_id": near[0]["memory_id"], "action": "updated", "previous": near[0]["content"]}
        rows = await self._q("INSERT INTO user_memories (user_id, kind, content, embedding, source_session_id) VALUES (%s, %s, %s, %s, %s) "
                             "RETURNING memory_id", (user_id, kind, content, vec, session_id))
        return {"memory_id": rows[0]["memory_id"], "action": "created"}

    async def retrieve(self, user_id: str, query: str) -> list[dict]:
        always = await self._q("SELECT memory_id, kind, content, updated_at FROM user_memories WHERE user_id = %s "
                               "AND kind IN ('profile', 'preference') ORDER BY updated_at DESC LIMIT 20", (user_id,))
        vec = await self.embed_query(query)
        facts = await self._q("SELECT memory_id, kind, content, updated_at FROM user_memories WHERE user_id = %s AND kind = 'fact' "
                              "AND 1 - (embedding <=> %s) >= 0.5 ORDER BY embedding <=> %s LIMIT %s", (user_id, vec, vec, self.top_k))
        return always + facts

    async def list(self, user_id: str) -> list[dict]:
        return await self._q("SELECT memory_id, kind, content, created_at, updated_at FROM user_memories WHERE user_id = %s "
                             "ORDER BY updated_at DESC", (user_id,))

    async def delete(self, user_id: str, memory_id: int) -> bool:
        return bool(await self._q("DELETE FROM user_memories WHERE memory_id = %s AND user_id = %s RETURNING memory_id", (memory_id, user_id)))
