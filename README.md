# Nexora Assistant — agentic enterprise conversational app

A conversational assistant over the fictional **Nexora** enterprise knowledge base. It holds multi-turn conversations with
persistent history, remembers users across sessions, answers from documents (RAG with citations) and a knowledge graph
(multi-hop relationships), and acts on enterprise systems through **42 MCP tools** — with explicit handling of tool/database
failures and prompt injection.

- Design document: [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) (architecture, technology choices and justification)
- Demo transcripts of complex multi-step queries, recorded with Claude Sonnet 5.5: [`demo/transcripts/`](demo/transcripts/)
- Evaluation cases and latest report: [`evals/cases/`](evals/cases/), [`evals/reports/report.md`](evals/reports/report.md)

| Requirement (assignment) | Where |
|---|---|
| 1. Conversational app: multi-turn, sessions, follow-ups, persistent history | `src/nexora/api`, `src/nexora/memory/session.py`, web UI at `/` |
| 2. Session memory + persistent per-user memory | `src/nexora/memory/` |
| 3. ≥35 MCP tools across domains | `src/nexora/mcp_server/` (42 tools) |
| 4. Vector DB / RAG with citations | `src/nexora/kb/chunker.py`, `src/nexora/ingest/vector_ingest.py`, `docs_*` tools |
| 5. Graph DB, multi-hop | `src/nexora/kb/parser.py`, `src/nexora/ingest/graph_builder.py`, `graph_*` tools |
| 6. Hybrid multi-step reasoning | `src/nexora/agent/loop.py` |
| 7. Reliability | `mcp_server/envelope.py`, `breaker.py`, `faults.py`, `agent/mcp_client.py`, `agent/citations.py` |
| 8. Security | `api/auth.py`, `kb/scanner.py`, `agent/untrusted.py`, `agent/actions.py`, `agent/prompts.py` |

## Prerequisites

- Docker Desktop (Compose v2.24+)
- An **OpenRouter API key** (the agent uses Claude Sonnet 5.5 and Claude Haiku 5.5 through OpenRouter)
- For running tests/evals from the host: [`uv`](https://docs.astral.sh/uv/) (Python 3.12 is installed by uv automatically)

## Setup and run

```bash
git clone https://github.com/Kartik1745/iCOUNTER-assessment.git
cd iCOUNTER-assessment
cp .env.example .env          # then set OPENROUTER_API_KEY and a long random JWT_SECRET (and ENABLE_FAULT_INJECTION=true for tests/evals/demo)
make up                       # builds the image; starts Postgres(pgvector), Neo4j, MCP server (:8001), app (:8000)
make ingest                   # schema + synthetic seed + knowledge graph + embeddings (idempotent)
open http://localhost:8000    # (or open it in any browser) sign in as alice / alice-demo-pass (also bob, carol)
```

`make ingest` prints what it loaded — expected: 57 graph nodes / 164 relationships, 149 document chunks from 47 documents,
1 chunk flagged for prompt injection.

The first `make up` downloads the local embedding model (`BAAI/bge-small-en-v1.5`, ~130 MB) into the image.

### Using the app

- **Sessions:** left sidebar — new conversation, switch, delete. History persists in Postgres.
- **Memory:** "What I remember about you" lists your persistent memories; × deletes one. Tell the assistant facts about
  yourself ("I'm on the Identity Platform team") and they carry over to new sessions.
- **Answers** carry numbered source markers that link to a sources list under the answer. A coloured rail shows how
  well-grounded the answer is: teal when every citation was checked against tool results, amber when sources are missing
  or some citations were removed, red when the answer failed. Tables, lists and code render properly; **Copy answer**
  copies the text without citation keys; the **tool activity** panel shows each call, its result and timing.
- **While an answer streams** you can **Stop** it, switch conversations (the answer reattaches when you come back), and
  scroll up freely (a **Jump to latest** button appears).
- **Ticket changes** proposed by the assistant appear as cards with the exact fields; nothing is written until you click
  the action button (e.g. **Create ticket**).
- Light and dark themes follow your system; the layout works down to phone width.

## Tests and evaluation

```bash
make test-web           # 12 renderer tests for the web UI (tables, citations, XSS escaping, streaming fences). Needs Node 20+.
make test               # 107 unit tests: parser, chunker, scanner, envelope, gateway, agent loop (scripted LLM), API isolation. No services, no API spend.
make test-integration   # 68 tests against the running stack: all 42 tools, KB facts, fault injection, and real DB outages
                        # (stops/starts the Neo4j and Postgres containers). Needs `make up && make ingest`. No API spend.
make eval               # 33 golden conversations end-to-end via the API + LLM judge -> evals/reports/report.md (spends tokens)
make demo               # D1–D6 complex multi-step demos -> demo/transcripts/*.md (spends tokens; D6 stops Neo4j briefly)
```

`make eval` options: `uv run python -m evals.run --only <id,...> | --category <name> | --no-judge | --report-name <stem>`.

Latest results (Claude Sonnet 5.5): full run 5 **32/33**; the one failure (a citation key invented for a "not found"
result, caught by the verifier) was fixed in the system prompt and the failure category re-run 5/5
(`evals/reports/report.md`, `report_run5_targeted_rerun.md`). Opus 5.5 scored 32/33 on run 4. Earlier runs and their
analysis are in `docs/ARCHITECTURE.md` §9.

`make test-integration`, `make eval` and `make demo` inject tool failures, so they need `ENABLE_FAULT_INJECTION=true` in `.env`
(then `make up`). It is off by default.

### Fault injection (demo/testing)

With `ENABLE_FAULT_INJECTION=true` in `.env`, the MCP server exposes a token-protected admin endpoint:

```bash
make fault TOOL=docs_search MODE=timeout     # modes: timeout | error | malformed | empty ; TOOL=* for all tools
make fault-clear
docker compose stop neo4j                     # real database outage; `docker compose start neo4j` to recover
```

## Configuration (`.env`)

| Variable | Default | Purpose |
|---|---|---|
| `OPENROUTER_API_KEY` | — (required) | LLM access via OpenRouter's Anthropic-compatible endpoint |
| `JWT_SECRET` | dev value | Signs login tokens — set a long random string |
| `AGENT_MODEL` / `AUX_MODEL` | `anthropic/claude-sonnet-5.5` / `anthropic/claude-haiku-5.5` | Main agent / summaries + eval judge (`anthropic/claude-opus-5.5` works as a drop-in main agent) |
| `AGENT_EFFORT` | `medium` | Claude effort level for the agent |
| `ENABLE_FAULT_INJECTION`, `FAULT_ADMIN_TOKEN` | `false`, `dev-fault-token` | Test-only fault endpoint on the MCP server |
| `DOCS_MIN_SCORE` | `0.62` | Similarity floor below which document search returns "no results" |

All settings live in `src/nexora/config.py`. All published ports bind to `127.0.0.1` only; the MCP server in particular is an
internal service (the app reaches it over the compose network).

## Sample dataset

- `data/kb/` — the provided Nexora knowledge base, **unchanged** (47 documents + entity catalog). Used for RAG and to build the graph.
- `data/seed/` — small **synthetic** "external systems" data the assignment's tool domains need but the KB does not contain,
  every record consistent with the KB (validated by `tests/unit/test_seed_consistency.py`):
  `employees.json` (the 12 people named in the KB), `oncall.json` (the 6 rotations named in the KB), `tickets.json`
  (28 tickets derived from incident follow-ups and project scope), `infra.json` (clusters, deployments incl. those the
  incidents describe, certificates, service health), `users.json` (3 demo login users).

## Project layout

```
src/nexora/
  kb/           parser (markdown -> entities/edges), aliases, chunker, injection scanner
  ingest/       graph builder (Neo4j), vector ingest (pgvector), seed loader, CLI
  mcp_server/   MCP server (42 tools in tools/), envelope, circuit breaker, fault injection
  agent/        agent loop, LLM client, MCP gateway, prompts, citation verifier, untrusted wrapper, actions
  memory/       sessions + rolling summary, persistent user memory
  api/          FastAPI app + auth;  web/  static UI
tests/unit  tests/integration  evals/  scripts/demo.py  docs/ARCHITECTURE.md
```

## Troubleshooting

- **Port already in use (5432/7474/7687/8000/8001):** stop the conflicting service or change the published port in `docker-compose.yml`.
- **"OPENROUTER_API_KEY is not set"** in answers: add it to `.env`, then `docker compose up -d app`.
- **Chat returns 503:** the MCP server is not reachable yet — check `docker compose logs mcp`.
