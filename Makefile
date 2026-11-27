.PHONY: up down ingest ingest-local test test-web test-integration eval demo fault fault-clear logs

include $(wildcard .env)
export
FAULT_ADMIN_TOKEN ?= dev-fault-token

up:            ## build and start postgres, neo4j, mcp server and app
	docker compose up -d --build

down:
	docker compose down

ingest:        ## schema + seed + graph + vectors (inside the app container)
	docker compose run --rm app python -m nexora.ingest.cli all

ingest-local:  ## same, from the host against the compose databases
	uv run python -m nexora.ingest.cli all

test:          ## unit tests (no services, no API spend)
	uv run pytest tests/unit -q

test-web:      ## web UI renderer tests (Node 20+)
	node --test tests/web/markdown.test.mjs

test-integration: ## needs `make up && make ingest`; uses the real DBs and MCP server, no API spend
	uv run pytest tests/integration -q

eval:          ## golden eval set end-to-end via the API (spends LLM tokens via OpenRouter)
	uv run python -m evals.run

demo:          ## runs demo queries D1-D6 and saves transcripts (spends LLM tokens via OpenRouter)
	uv run python scripts/demo.py

fault:         ## make fault TOOL=docs_search MODE=timeout   (modes: timeout|error|malformed|empty, TOOL=* for all)
	curl -s -X POST localhost:8001/admin/faults -H "X-Admin-Token: $(FAULT_ADMIN_TOKEN)" -H 'content-type: application/json' \
	  -d '{"tool": "$(TOOL)", "mode": "$(MODE)"}'; echo

fault-clear:
	curl -s -X DELETE localhost:8001/admin/faults -H "X-Admin-Token: $(FAULT_ADMIN_TOKEN)"; echo

logs:
	docker compose logs -f mcp app
