"""Documentation domain: semantic search over the KB (pgvector) and document/runbook retrieval."""
from __future__ import annotations

import difflib
from typing import Any

from nexora.config import settings
from nexora.embeddings import aembed_query
from nexora.mcp_server.common import Backends, Resolver, clamp, dedupe_sources, doc_source
from nexora.mcp_server.envelope import BackendUnavailable, ToolError, ok

CATEGORIES = {"architecture", "company", "customers", "incidents", "policies", "products", "projects", "runbooks", "security", "services", "teams"}


def register(srv, b: Backends, r: Resolver, envelope) -> None:
    async def _search(query: str, category: str | None, entity_id: str | None, top_k: int) -> tuple[list[dict], float | None]:
        vec = await aembed_query(query)
        rows = await b.pg(
            """SELECT chunk_id, doc_path, title, section, content, entity_ids, injection_flags,
                      1 - (embedding <=> %(v)s) AS score
               FROM doc_chunks WHERE (%(cat)s::text IS NULL OR category = %(cat)s)
                 AND (%(eid)s::text IS NULL OR %(eid)s = ANY(entity_ids))
               ORDER BY embedding <=> %(v)s LIMIT %(k)s""", {"v": vec, "cat": category, "eid": entity_id, "k": top_k})
        best = rows[0]["score"] if rows else None
        return [x for x in rows if x["score"] >= settings().docs_min_score], best

    def _result(x: dict) -> dict:
        return {"citation": f"doc:{x['doc_path']}#{x['section']}", "doc_path": x["doc_path"], "title": x["title"], "section": x["section"],
                "score": round(x["score"], 3), "content": x["content"], "injection_flags": x["injection_flags"]}

    @srv.tool(description=(
        "Semantic search over the enterprise knowledge base (runbooks, policies, architecture, incidents, services, ...). "
        "Returns the most relevant document sections with citation keys. Optional category filter "
        f"({', '.join(sorted(CATEGORIES))}) and entity_id filter (e.g. SVC-PAY). Returns no results rather than weak matches."))
    @envelope
    async def docs_search(query: str, category: str | None = None, entity_id: str | None = None, top_k: int = 5) -> dict[str, Any]:
        if not query.strip():
            raise ToolError("invalid_args", "query must not be empty.")
        if category and category not in CATEGORIES:
            raise ToolError("invalid_args", f"Unknown category '{category}'.", suggestions=sorted(CATEGORIES))
        hits, best = await _search(query, category, entity_id.upper() if entity_id else None, clamp(top_k, 1, 10))
        data = {"query": query, "results": [_result(x) for x in hits]}
        if not hits:
            data["note"] = (f"No document section matched with sufficient relevance (best similarity "
                            f"{round(best, 3) if best is not None else 'n/a'} < {settings().docs_min_score}).")
        return ok(data, sources=[{"citation": x["citation"], "label": f"{x['title']} > {x['section']}"} for x in data["results"]])

    @srv.tool(description="Get the full text of one KB document (all sections in order) or a single section. doc_path like 'runbooks/payment-database-failure.md'.")
    @envelope
    async def docs_get(doc_path: str, section: str | None = None) -> dict[str, Any]:
        rows = await b.pg("SELECT doc_path, title, section, content, injection_flags FROM doc_chunks WHERE doc_path = %s ORDER BY position", (doc_path.strip(),))
        if not rows:
            paths = [x["doc_path"] for x in await b.pg("SELECT DISTINCT doc_path FROM doc_chunks")]
            raise ToolError("not_found", f"No document '{doc_path}'.", suggestions=difflib.get_close_matches(doc_path, paths, n=3, cutoff=0.3))
        if section:
            rows = [x for x in rows if x["section"].lower() == section.lower()]
            if not rows:
                raise ToolError("not_found", f"No section '{section}' in {doc_path}.")
        return ok({"doc_path": doc_path, "title": rows[0]["title"],
                   "sections": [{"citation": f"doc:{x['doc_path']}#{x['section']}", "section": x["section"], "content": x["content"],
                                 "injection_flags": x["injection_flags"]} for x in rows]},
                  sources=[{"citation": f"doc:{x['doc_path']}#{x['section']}", "label": f"{x['title']} > {x['section']}"} for x in rows])

    @srv.tool(description="List KB documents (path, title, number of sections), optionally by category.")
    @envelope
    async def docs_list(category: str | None = None) -> dict[str, Any]:
        rows = await b.pg(
            """SELECT doc_path, min(title) AS title, min(category) AS category, count(*) AS sections FROM doc_chunks
               WHERE %s::text IS NULL OR category = %s GROUP BY doc_path ORDER BY doc_path""", (category, category))
        return ok(rows, sources=[])

    @srv.tool(description=(
        "Find the runbook(s) for a service (e.g. SVC-PAY) or a topic, returning each runbook's full text with section citations. "
        "Also returns general runbooks (e.g. incident escalation)."))
    @envelope
    async def docs_find_runbook(service_id: str | None = None, topic: str | None = None) -> dict[str, Any]:
        if not service_id and not topic:
            raise ToolError("invalid_args", "Provide service_id or topic.")
        sid = r.optional(service_id, "Service")
        warnings, paths = [], []
        if sid:
            try:
                rb = await b.cypher("MATCH (rb:Runbook)-[:APPLIES_TO]->(:Service {id: $id}) RETURN rb.doc_path AS doc_path", id=sid)
                paths = [x["doc_path"] for x in rb]
            except BackendUnavailable:
                warnings.append("Graph unavailable: runbook lookup fell back to semantic search.")
                hits, _ = await _search(f"runbook {sid}", "runbooks", sid, 3)
                paths = list(dict.fromkeys(x["doc_path"] for x in hits))
        if topic and not paths:
            hits, _ = await _search(topic, "runbooks", None, 3)
            paths = list(dict.fromkeys(x["doc_path"] for x in hits))
        general = ["runbooks/incident-escalation.md"]
        rows = await b.pg("SELECT doc_path, title, section, content FROM doc_chunks WHERE doc_path = ANY(%s) ORDER BY doc_path, position",
                          (list(dict.fromkeys(paths + general)),))
        docs: dict[str, dict] = {}
        for x in rows:
            d = docs.setdefault(x["doc_path"], {"doc_path": x["doc_path"], "title": x["title"], "general": x["doc_path"] in general and x["doc_path"] not in paths, "sections": []})
            d["sections"].append({"citation": f"doc:{x['doc_path']}#{x['section']}", "section": x["section"], "content": x["content"]})
        if not paths:
            warnings.append(f"No runbook specific to {sid or topic!r} was found; only general runbooks are returned.")
        return ok({"service_id": sid, "topic": topic, "runbooks": list(docs.values())},
                  sources=dedupe_sources([{"citation": s["citation"], "label": f"{d['title']} > {s['section']}"} for d in docs.values() for s in d["sections"]]),
                  warnings=warnings)
