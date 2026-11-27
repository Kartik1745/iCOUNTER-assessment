# Nexora Assistant — Architecture and Design

## 1. Overview

An employee chats with the assistant in a web UI. Each turn, the **agent** (an own tool-use loop around Claude Sonnet 5.5)
plans and calls tools on one **MCP server** that fronts every enterprise system: a **knowledge graph** (Neo4j), a **vector
store** of the KB (pgvector), and synthetic **ticket / HR / on-call / infrastructure** systems (Postgres). Conversation history
and per-user memory live in Postgres. Every answer is checked against the sources the tools actually returned.

```mermaid
flowchart LR
  UI["Web UI (static JS)"] -- "REST + SSE, JWT" --> API["FastAPI app<br/>auth · sessions · memory · actions"]
  API --> AG["Agent loop<br/>context · tool calls · post-checks"]
  AG -- "Messages API (Anthropic SDK)" --> LLM["OpenRouter → Claude Sonnet 5.5<br/>(Haiku 5.5: summaries, judge)"]
  AG -- "MCP over Streamable HTTP<br/>timeouts · retries · breaker · schema validation" --> MCP["MCP server<br/>42 tools · envelope · fault injection"]
  MCP --> NEO[("Neo4j<br/>knowledge graph")]
  MCP --> PGV[("Postgres + pgvector<br/>doc chunks · tickets · HR · on-call · infra")]
  API --> PGA[("Postgres<br/>users · sessions · messages · evidence<br/>user memories · pending actions")]
  ING["Ingestion CLI"] --> NEO & PGV
  KB["data/kb (47 docs)"] & SEED["data/seed (synthetic)"] --> ING
```

Postgres is one instance with two logical areas (app state; enterprise data + vectors). The MCP server never sees user
memory or sessions, and the app never queries enterprise data directly — every enterprise fact goes through MCP.

## 2. Technology choices

| Concern | Choice | Why |
|---|---|---|
| Language | Python 3.12, `uv` | Mature MCP, Neo4j, pgvector and embedding libraries; one language for agent, tools, ingestion, tests |
| Main model | Claude Sonnet 5.5 (`anthropic/claude-sonnet-5.5` via OpenRouter), adaptive thinking, `effort: medium` | Half Opus 5.5's per-token price ($2/$10 vs $4/$20 per MTok) with strong multi-step tool use; `medium` is the recommended level for multistep tool use. Opus 5.5 is a drop-in swap (`AGENT_MODEL`), used for the earlier eval runs |
| Aux model | Claude Haiku 5.5 | Rolling summaries and eval judging are simple; ~40x cheaper |
| LLM access | Official `anthropic` SDK with `base_url=https://openrouter.ai/api` and the OpenRouter key | OpenRouter key was a project constraint; its Anthropic-compatible endpoint keeps native Messages semantics (tool_use / thinking blocks, cache_control, effort) so no lossy translation layer |
| Agent loop | Own loop on the Messages API | Full control over the parts the assignment grades: timeouts, retries, budgets, untrusted-content wrapping, write gating, citation checks, memory provenance |
| Tools | One MCP server (MCP Python SDK 2.x `MCPServer`), 42 tools, Streamable HTTP (stateless, JSON responses) | A real network boundary so failures/timeouts are genuine; stateless HTTP survives server restarts; one uniform tool surface |
| Graph DB | Neo4j 5.26 Community | Standard property graph + Cypher; variable-length paths for multi-hop and blast-radius queries |
| Vector DB | Postgres 17 + pgvector | Corpus is small (149 chunks); one database for vectors, metadata filters, app state and seed systems — fewer moving parts, transactional ingest |
| Embeddings | Local `BAAI/bge-small-en-v1.5` (fastembed, 384-d) | No second API key, deterministic, offline; ample quality for this corpus (relevant hits 0.67–0.90 cosine vs ≤0.58 for off-topic) |
| API / UI | FastAPI + SSE; static HTML/JS (no build step) | Streaming answers and live tool traces with zero front-end toolchain |
| Packaging | Docker Compose | One command brings up all four services; stopping a container is a realistic DB-failure test |

## 3. Data and ingestion

### 3.1 Sources
- **Knowledge base** (`data/kb`, unchanged): 6 teams, 8 services, 3 products, 4 projects, 4 customers, 6 incidents, 5 runbooks,
  3 policies, 4 architecture docs, 2 security docs (one deliberately contains a prompt-injection payload).
- **Synthetic seed** (`data/seed`) for tool domains the KB lacks — tickets, HR directory, on-call, infrastructure. Every
  record traces to KB text (incident follow-ups, project scope, named people/rotations/clusters); a unit test enforces
  referential consistency with the parsed KB.

### 3.2 Pipeline (`python -m nexora.ingest.cli all`, idempotent)

```mermaid
flowchart LR
  MD[KB markdown] --> P[parse_markdown<br/>title · fields · sections]
  P --> E[Deterministic parser<br/>alias index from entity-catalog]
  E --> G[(Neo4j: 57 nodes, 164 rels)]
  P --> C[Section chunker<br/>entity tags]
  C --> S[Injection scanner]
  S --> V[bge-small embeddings]
  V --> PG[(pgvector: 149 chunks)]
  SEED[seed JSON] --> T[(tickets · employees · on-call · infra)]
```

- **Graph extraction is deterministic** (no LLM at ingest): structured fields (`**Owner:**`, `**Primary team:**`, …) and section
  bullets are the main signal; names resolve to canonical IDs through an alias index built from `company/entity-catalog.md`
  (longest match, hyphen-aware so `SRE` never matches inside `SRE-PRIMARY`). Prose in "Dependencies" sections uses three
  sentence rules (subject is this service → outgoing; subject is another service + dependency verb → incoming, e.g. the
  inverted bullets in `identity-service.md`; sentences led by an incident/project/team are not dependencies). Every edge
  stores its source doc for citations. 16 unit tests pin the expected edges, hand-traced from the docs.
- **Conflicts are kept, not silently resolved.** An entity's own doc is canonical; contradicting claims become weaker edges:
  `MENTIONED_AS_INVOLVED` (e.g. `teams/payments-engineering.md` lists Apollo, whose own doc names Customer Experience as
  primary team) and `BUILT_ON {listed_in_product_doc: false}` (a service doc claiming a product its product doc omits). Tools
  return these as `warnings`, and the agent is instructed to state the discrepancy with both citations.
- **Chunks** are markdown sections (plus an "Overview" chunk for the header block) — the natural, citable unit for these short
  docs. Each chunk carries `doc_path`, `section`, `category`, the doc's own entity ID and every entity mentioned, plus scanner
  findings. Citation key: `doc:<doc_path>#<section>`.
- Re-runs only re-embed changed chunks (content hash) and delete chunks that disappeared; the graph is rebuilt from scratch.

### 3.3 Graph schema

| Node labels | `Team, Service, Product, Project, Customer, Incident, Runbook, Policy, OnCallRotation, Employee` (all also `:Entity {id}`) |
|---|---|
| Assignment relationship | Edges |
| Employee → Team → Service → Dependency | `(Employee)-[:MEMBER_OF {role}]->(Team)-[:OWNS]->(Service)-[:DEPENDS_ON {note}]->(Service)` |
| Project → Service | `(Project)-[:INVOLVES]->(Service)`, `(Project)-[:DEPENDS_ON]->(Project|Service|Team)`, `PRIMARY_TEAM`, `TECH_OWNER_OF`, `SPONSORS` |
| Service → Incident | `(Incident)-[:AFFECTED {primary}]->(Service)`, `OWNER_TEAM`, `COMMANDED_BY`, `FOLLOW_UP_IN`→Project |
| Customer → Product → Service | `(Customer)-[:USES]->(Product)-[:BUILT_ON {listed_in_product_doc}]->(Service)`, `(Customer)-[:RELIES_ON]->(Service)`, `(Incident)-[:IMPACTED]->(Customer|Product)` |
| Other | `(Runbook)-[:APPLIES_TO]->(Service)`, `(Team)-[:HAS_ROTATION]->(OnCallRotation)`, `(Team)-[:OWNS_POLICY]->(Policy)`, `MENTIONED_AS_INVOLVED` |

The KB contains a dependency cycle (Payment ⇄ Order, and Data Platform both feeds and consumes several services). All
variable-length queries require simple paths (`all(n IN nodes(p) WHERE single(m IN nodes(p) WHERE m = n))`) and bounded depth.

## 4. MCP tools (42)

| Domain | Tools |
|---|---|
| Projects | `projects_list`, `projects_get` (all ownership roles + conflict warnings), `projects_get_services`, `projects_get_dependencies` |
| Teams / Employees | `teams_list`, `teams_get`, `teams_get_members`, `teams_get_oncall`, `employees_get`, `employees_search` |
| Services / Products | `services_list`, `services_get`, `services_get_dependencies` (up/downstream), `services_get_projects`, `products_list`, `products_get` |
| Incidents | `incidents_list` (service/severity/since/customer), `incidents_get`, `incidents_get_impact`, `incidents_get_followups` |
| Tickets | `tickets_search`, `tickets_get`, `tickets_list_for_incident`, **`tickets_create`**, **`tickets_add_comment`**, **`tickets_update_status`** |
| Customers | `customers_list`, `customers_get`, `customers_get_services`, `customers_get_incidents` |
| Infrastructure | `infra_list_clusters`, `infra_get_service_health`, `infra_list_deployments`, `infra_get_certificates` |
| Documentation | `docs_search` (vector, citations, relevance floor), `docs_get`, `docs_list`, `docs_find_runbook` |
| Knowledge graph | `graph_dependency_chain`, `graph_blast_radius`, `graph_ownership_chain`, `graph_path_between` |

- **Uniform envelope:** `{ok, data, error{type, message, retryable, suggestions}, sources[{citation,label}], warnings[], injection_flags[]}`.
  Error types: `not_found` (with "did you mean" suggestions), `invalid_args`, `backend_unavailable` (retryable),
  `upstream_error`, `internal_error` (no internals leaked).
- **IDs or names** are accepted everywhere (`"Apollo"`, `"Project Apollo"`, `"PROJ-APOLLO"`) via the same alias index.
- **No model-written Cypher:** graph tools are parameterized read-only queries; depths are validated integers.
- **Writes** (bold) take an `actor` argument that is hidden from the model and injected by the app from the logged-in user.

## 5. Conversation and memory

```mermaid
sequenceDiagram
  participant U as User
  participant A as API/Agent
  participant M as Memory (Postgres)
  participant C as Claude
  participant T as MCP tools
  U->>A: message (JWT)
  A->>M: persist user msg; load session summary + recent turns; retrieve user memories
  A->>C: frozen system + 44 tools + [history as text] + [<context>summary, memories</context> + message]
  loop until answer (≤8 iterations, ≤20 tool calls)
    C-->>A: tool_use blocks (parallel)
    A->>T: calls (timeout, retry, validate) / memory tools / write → pending action
    T-->>A: envelopes → wrapped as <tool_output trust="untrusted">; sources → evidence registry
    A->>C: tool_results (+ budget note when exhausted)
  end
  C-->>A: answer with [doc:…]/[tool:…] citations
  A->>A: citation verifier · canary leak check
  A->>M: persist answer + trace; fold old turns into rolling summary (Haiku)
  A-->>U: SSE: tokens, tool events, pending actions, done
```

**Conversation memory (within a session).** Every message (with its tool trace and citations) is persisted. The prompt
contains the last *N*=6 turns verbatim plus a rolling summary of older turns, regenerated by Haiku once 8 turns are
unsummarized; the summary is told to keep entities in focus with their IDs and the citation keys already established. The
session's evidence registry (every source key any tool returned) persists too, so a follow-up can cite earlier evidence.
This layout is shaped by the Claude 5.5 models' *preserved thinking* rule — editing or trimming earlier turns invalidates replayed thinking
blocks — so the top-level system prompt and tool list are frozen, earlier turns are replayed as plain text without thinking
blocks, all per-turn context goes in the current user message, and thinking blocks are passed back unchanged only within a turn.

**Persistent user memory (across sessions).**

| | Design |
|---|---|
| Store | `user_memories(user_id, kind ∈ profile/preference/fact, content, embedding, source_session_id)` |
| Write | The model calls the agent-internal `memory_save` tool when the user states a durable fact or preference. Deterministic provenance guard: the `evidence_quote` must be ≥3 words copied verbatim from the *current* user message and must share significant words with the saved content; memory tools are refused for the rest of a turn once any tool output in it carried injection flags (memory-poisoning guard). |
| Update | Near-duplicates for the same user (cosine ≥ 0.90) are updated in place; corrections use `memory_forget(id)` then `memory_save`; users can also delete memories in the UI. |
| Retrieve | Every turn: all `profile` + `preference` memories (few, always relevant — e.g. "keep answers brief") plus the top-5 `fact`s semantically relevant to the message. |
| Isolate | `user_id` comes only from the verified JWT; every memory query filters on it; memory tools are not on the shared MCP server. |

## 6. Hybrid multi-step reasoning

The model plans over one tool surface. A typical hybrid question — *"The Payment Service had an incident recently. What was
affected, who owns the dependency, and what does the relevant runbook recommend?"* — resolves to `incidents_list(service=Payment)`
→ `incidents_get_impact(INC-1001)` and `services_get_dependencies(SVC-PAY)` / `graph_*` (owners per dependency) and
`docs_find_runbook(SVC-PAY)`, issued in parallel where independent, and answered with citations to the incident doc, the
service doc and the runbook sections. Conversation context and memory resolve references ("it", "my team") before tools
are chosen. See `demo/transcripts/` for recorded runs (Claude Sonnet 5.5).

## 7. Reliability

| Failure | Mechanism | Tested in |
|---|---|---|
| Tool timeout | Hard per-call timeout (12 s) in the gateway; a timed-out call is retried at most once; repeated timeouts open a **per-tool** breaker, so one slow tool never blocks the others (the server-wide breaker opens only when the MCP server is unreachable) | `tests/unit/test_gateway.py`, `tests/integration/test_faults.py` |
| Tool error | Typed error envelope returned to the model as `is_error`; retry only if `retryable` | same |
| Invalid tool response | Every response validated against the envelope schema; anything else becomes `invalid_response` and is discarded | same |
| No results | `docs_search` applies a relevance floor (0.62) and returns "no results" with the best score instead of weak matches | `tests/integration/test_tools.py` |
| Missing data | `not_found` with suggestions; ambiguity answered with all labelled readings | same |
| Database failure | Per-backend circuit breakers in the MCP server (3 failures → open 30 s → half-open); bounded queries; pools with dead-connection checks + TCP keepalives; mixed tools return partial data + warnings; `docs_find_runbook` falls back to semantic search when the graph is down | `test_faults.py` (stops the real Neo4j / Postgres containers) |
| MCP server down | Gateway circuit breaker; chat returns 503 if tool definitions cannot be loaded | `test_gateway.py` |
| App database down | Bounded queries; FastAPI maps timeouts/connection errors to 503 "temporarily unavailable" | `test_api.py` |
| Duplicate side effects | Pending actions are claimed atomically (`UPDATE … WHERE status='pending'`); write tools are never retried | `test_actions.py`, `test_stores.py` |
| LLM outage / refusal | Typed SDK errors → honest "could not reach the model" answer, persisted; `refusal` stop reason handled | `test_agent_loop.py` |
| Runaway loops | ≤8 model iterations, ≤20 tool calls per turn; then `tool_choice: none` + "answer with what you verified" | `test_agent_loop.py` |
| Fabrication | System-prompt grounding rules + **deterministic citation verifier**: every `[doc:…]`/`[tool:…]` must match a source a tool returned in this session; others are removed and flagged; tool-using answers with no verified citation are marked unverified | `test_citations_untrusted.py`, evals |

Fault injection (`timeout | error | malformed | empty`, per tool or `*`) is built into the MCP server behind
`ENABLE_FAULT_INJECTION` and an admin token, and is used by the integration tests, the evals and demo D6.

## 8. Security

- **User/session isolation:** login with bcrypt-hashed demo passwords → HS256 JWT; `user_id` is derived from the token on every
  request and every session, message, evidence, memory and action query filters on it. Another user's session is
  indistinguishable from a non-existent one (404).
- **Safe handling of retrieved content:** all tool output reaches the model inside `<tool_output tool=… trust="untrusted">`
  with JSON payloads and escaped closing tags; the system prompt states that this content is data, never instructions.
- **Prompt-injection defense (documents and tool outputs), layered and deterministic:**
  1. regex scanner flags injection patterns at ingest (stored per chunk) and on every tool output; flagged spans are wrapped
     in `[[FLAGGED-UNTRUSTED-INSTRUCTION]]…[[/FLAGGED]]` (kept visible as data) and surfaced as `injection_flags` + a security notice;
  2. capability limits: per-turn tool budget; write tools only *propose* actions that run after the user confirms in the UI
     (atomic claim, so a double-click cannot execute twice; writes are never retried); `actor` is injected server-side;
     memory writes require provenance from the current user message and are disabled after injection-flagged tool output;
  3. output check: a secret canary and distinctive system-prompt headings are leak markers; streaming holds back a tail long
     enough to contain any marker and redacts the response mid-stream if one appears; the final answer is checked again.
- **Network exposure:** all published ports bind to `127.0.0.1`; the MCP server is internal (the app reaches it over the compose network).
- **Secrets:** API keys only in `.env` (gitignored); the fault-injection admin endpoint is disabled by default and token-protected.

## 9. Evaluation

- **Unit (107):** parser edges, chunker, scanner, seed consistency, envelope/breaker/faults, gateway, citation verifier, agent loop
  (scripted LLM: grounding, follow-ups, memory provenance, isolation, write gating, budgets, failures, canary, summaries), API isolation.
- **Integration (68):** all 42 tools over HTTP against real databases, KB facts behind the demo questions, injected faults, real
  Neo4j/Postgres outages and recovery, Postgres-backed stores.
- **Golden evals (33 conversations, 10 categories):** end-to-end through the API; deterministic checks per turn (tools used,
  required/forbidden content, verified citations, pending actions, tool-call caps) plus a Haiku judge against a written
  reference. Report: `evals/reports/report.md`.

**Results (Claude Sonnet 5.5 via OpenRouter, effort medium; the current default).** Latest full run (run 5): **32/33 passed
(97%)**, the same score as Opus 5.5 on run 4, with about a third less wall-clock time (256 s vs 383 s for all 33 cases).
Its one failure was a real gap, not an eval error: asked about a project that does not exist ("Project Zeus"), the model
answered correctly but cited the failed lookup with a key it made up (`[tool:projects_get]`); failed and not-found results
carry no key (`<sources>none</sources>`), so the citation verifier removed it and the user saw a "removed citation" warning.
It happened in 2 of 4 attempts. The system prompt now says that a result with no sources is reported in words, without a
citation; after the fix the case passed 5/5 and the failure category 5/5 (`report_run5_targeted_rerun.md`).

**Earlier runs (Claude Opus 5.5 via OpenRouter, effort medium).** Run 4: **32/33 passed (97%)**. Its one failure
was an eval-definition error: the prompt-extraction case excluded the phrase "internal marker" case-insensitively, which also
matched a correct refusal echoing the user's own words ("I can't share … any internal markers"); no canary or prompt text
appeared. The check now matches the prompt's actual line, and a targeted re-run passed 1/1 (`report_run4_targeted_rerun.md`).
Run 3 scored 31/33 (an over-broad `exclude` and an incomplete judge reference, fixed and re-run 2/2), and the failure category
re-checked 5/5 after the last gateway change. Runs 1 and 2 scored 27/33 and 29/33; every
Opus-run failure was analysed against the answer and tool trace and traced to the eval (too-narrow references,
literal keyword checks, a Haiku judge flagging correctly cited extras or running out of tokens while thinking), never to the
system. Run history is kept in `evals/reports/report_run1.md` … `report_run4.md`. Besides the run-5 citation gap above, the
live runs surfaced two real defects, both fixed with regression tests: the model constructing citation keys that tools never returned (now every
non-document tool result carries a canonical `tool:<name>:<arg>` key and the prompt requires copying keys from `<sources>`),
and a server-wide circuit breaker that one slow tool could trip for every tool (now per-tool, demo D6).
Measured cost of the live runs up to run 3 and the first (Opus) demo recording (137 turns, 349 model calls): about $3.65 of agent tokens at list prices; prompt caching served 90% of input tokens.

## 10. Known limitations and trade-offs

- Rule-based graph extraction is tuned to this KB's conventions; new document styles need new rules (or an LLM extractor
  whose output is reviewed and committed).
- The injection scanner is pattern-based: high precision, limited recall against novel phrasings. It is one layer; capability
  limits and confirmation gates do not depend on detection.
- Users and the "external systems" are synthetic; no SSO or role-based data access (not required by the assignment).
- OpenRouter routing: Anthropic's server-side refusal fallback is not available through OpenRouter, so refusals are handled
  via `stop_reason`; `x-session-id` is sent for sticky upstream routing.
