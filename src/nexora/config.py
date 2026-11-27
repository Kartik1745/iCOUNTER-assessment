"""Central configuration (env vars / .env). One place for every tunable used across services."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ROOT / ".env", extra="ignore")

    # data
    kb_dir: Path = ROOT / "data" / "kb"
    seed_dir: Path = ROOT / "data" / "seed"

    # storage
    postgres_dsn: str = "postgresql://nexora:nexora@localhost:5432/nexora"
    neo4j_uri: str = "bolt://localhost:7687"
    neo4j_user: str = "neo4j"
    neo4j_password: str = "nexora-graph-pass"

    # embeddings (local, 384-dim)
    embedding_model: str = "BAAI/bge-small-en-v1.5"
    embedding_dim: int = 384
    embedding_cache_dir: str | None = None  # baked into the Docker image
    docs_min_score: float = 0.62  # cosine similarity below this counts as "no relevant result"
    memory_top_k: int = 5
    memory_dedupe_threshold: float = 0.90

    # MCP
    mcp_url: str = "http://localhost:8001/mcp"
    mcp_host: str = "127.0.0.1"
    mcp_port: int = 8001
    mcp_allowed_hosts: str = "localhost:*,127.0.0.1:*,mcp:*"
    enable_fault_injection: bool = False
    fault_admin_token: str = "dev-fault-token"
    backend_timeout_s: float = 5.0

    # LLM: Claude models via OpenRouter's Anthropic-compatible Messages endpoint (official anthropic SDK, base_url override)
    openrouter_api_key: str = ""
    llm_base_url: str = "https://openrouter.ai/api"  # SDK appends /v1/messages
    agent_model: str = "anthropic/claude-sonnet-5.5"  # cheaper default; anthropic/claude-opus-5.5 also works unchanged
    agent_effort: str = "medium"
    aux_model: str = "anthropic/claude-haiku-5.5"
    max_tokens: int = 64000

    # agent loop limits
    tool_timeout_s: float = 12.0
    tool_retries: int = 2
    max_iterations: int = 8
    max_tool_calls: int = 20
    recent_turns: int = 6       # verbatim user/assistant turns kept in the prompt
    summarize_after_turns: int = 8

    # auth
    jwt_secret: str = "dev-only-insecure-jwt-secret-change-me-in-.env"
    jwt_ttl_minutes: int = 480


@lru_cache
def settings() -> Settings:
    return Settings()
