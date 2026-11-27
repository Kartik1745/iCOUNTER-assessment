"""Local embedding model (fastembed, BAAI/bge-small-en-v1.5). Shared by ingest, docs_search and user memory.

`passage_embed` / `query_embed` apply the model's own query/passage conventions. Vectors are
L2-normalised, so cosine similarity == dot product.
"""
from __future__ import annotations

import asyncio
from functools import lru_cache

import numpy as np

from nexora.config import settings


@lru_cache
def _model():
    from fastembed import TextEmbedding

    s = settings()
    return TextEmbedding(model_name=s.embedding_model, cache_dir=s.embedding_cache_dir)


def embed_passages(texts: list[str]) -> list[np.ndarray]:
    return [np.asarray(v, dtype=np.float32) for v in _model().passage_embed(texts)]


def embed_query(text: str) -> np.ndarray:
    return np.asarray(next(iter(_model().query_embed([text]))), dtype=np.float32)


async def aembed_query(text: str) -> np.ndarray:
    return await asyncio.to_thread(embed_query, text)


async def aembed_passage(text: str) -> np.ndarray:
    return (await asyncio.to_thread(embed_passages, [text]))[0]
