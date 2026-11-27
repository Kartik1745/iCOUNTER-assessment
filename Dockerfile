FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy EMBEDDING_CACHE_DIR=/opt/fastembed PATH="/app/.venv/bin:$PATH"

COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project

COPY src ./src
COPY data ./data
RUN uv sync --frozen --no-dev
# Bake the local embedding model into the image so containers start offline.
RUN python -c "from nexora.embeddings import embed_query; embed_query('warmup')"

EXPOSE 8000 8001
