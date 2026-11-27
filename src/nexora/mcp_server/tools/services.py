"""Services and Products domains (graph-backed)."""
from __future__ import annotations

from typing import Any, Literal

from nexora.mcp_server.common import Backends, Resolver, dedupe_sources, doc_source
from nexora.mcp_server.envelope import ok


def register(srv, b: Backends, r: Resolver, envelope) -> None:
    @srv.tool(description="List all services with their owning team.")
    @envelope
    async def services_list() -> dict[str, Any]:
        rows = await b.cypher(
            """MATCH (s:Service) OPTIONAL MATCH (t:Team)-[:OWNS]->(s)
               RETURN s.id AS service_id, s.name AS name, t.id AS owner_team_id, t.name AS owner_team, s.doc_path AS doc_path
               ORDER BY service_id""")
        return ok(rows, sources=dedupe_sources([doc_source(x["doc_path"], x["name"]) for x in rows]))

    @srv.tool(description=(
        "Get one service: description, responsibilities, reliability notes, owning team, products built on it, "
        "projects involving it, incidents where it was the primary service, and runbooks. Accepts ID (SVC-PAY) or name."))
    @envelope
    async def services_get(service_id: str) -> dict[str, Any]:
        sid = r.entity(service_id, "Service")
        rows = await b.cypher(
            """MATCH (s:Service {id: $id})
               OPTIONAL MATCH (t:Team)-[:OWNS]->(s)
               OPTIONAL MATCH (p:Product)-[bo:BUILT_ON]->(s)
               OPTIONAL MATCH (pr:Project)-[:INVOLVES]->(s)
               OPTIONAL MATCH (i:Incident)-[:AFFECTED]->(s)
               OPTIONAL MATCH (rb:Runbook)-[:APPLIES_TO]->(s)
               RETURN s {.*} AS s, t {.id, .name, .oncall_rotation} AS owner,
                      collect(DISTINCT {id: p.id, name: p.name, listed_in_product_doc: bo.listed_in_product_doc, sources: bo.sources}) AS products,
                      collect(DISTINCT pr {.id, .name, .status}) AS projects,
                      collect(DISTINCT i {.id, .name, .date, .severity}) AS incidents,
                      collect(DISTINCT rb {.id, .name, .doc_path}) AS runbooks""", id=sid)
        row = rows[0]
        s = row["s"]
        products = [p for p in row["products"] if p["id"]]
        warnings = [f"{s['doc_path']} says {p['name']} uses this service, but {p['name']}'s product doc does not list it as a core service."
                    for p in products if p["listed_in_product_doc"] is False]
        data = {"service_id": sid, "name": s["name"], "description": s.get("description"),
                "responsibilities": s.get("responsibilities", []), "reliability_notes": s.get("reliability_notes"),
                "design_rules": s.get("design_rules"), "owner_team": row["owner"], "products": products,
                "projects": row["projects"], "incidents": sorted(row["incidents"], key=lambda x: x["date"], reverse=True),
                "runbooks": row["runbooks"]}
        return ok(data, sources=dedupe_sources([doc_source(s["doc_path"], s["name"])] + [doc_source(x["doc_path"]) for x in row["runbooks"]]),
                  warnings=warnings)

    @srv.tool(description=(
        "Direct service dependencies with the KB's wording and each dependency's owning team. "
        "direction='upstream' = services this service depends on; 'downstream' = services that depend on it. "
        "For multi-hop chains use graph_dependency_chain."))
    @envelope
    async def services_get_dependencies(service_id: str, direction: Literal["upstream", "downstream"] = "upstream") -> dict[str, Any]:
        sid = r.entity(service_id, "Service")
        pattern = "(s:Service {id: $id})-[d:DEPENDS_ON]->(x:Service)" if direction == "upstream" else "(x:Service)-[d:DEPENDS_ON]->(s:Service {id: $id})"
        rows = await b.cypher(
            f"""MATCH {pattern} OPTIONAL MATCH (t:Team)-[:OWNS]->(x)
                RETURN x.id AS service_id, x.name AS service, t.id AS owner_team_id, t.name AS owner_team,
                       d.note AS kb_statement, d.sources AS sources ORDER BY service_id""", id=sid)
        srcs = [doc_source(p) for x in rows for p in (x["sources"] or [])]
        return ok({"service_id": sid, "direction": direction, "dependencies": rows}, sources=dedupe_sources(srcs))

    @srv.tool(description="Projects that involve or depend on a service.")
    @envelope
    async def services_get_projects(service_id: str) -> dict[str, Any]:
        sid = r.entity(service_id, "Service")
        rows = await b.cypher(
            """MATCH (p:Project)-[rel:INVOLVES|DEPENDS_ON]->(s:Service {id: $id})
               OPTIONAL MATCH (p)-[:PRIMARY_TEAM]->(t:Team)
               RETURN p.id AS project_id, p.name AS name, p.status AS status, type(rel) AS relation,
                      t.id AS primary_team_id, p.doc_path AS doc_path ORDER BY project_id""", id=sid)
        return ok({"service_id": sid, "projects": rows}, sources=dedupe_sources([doc_source(x["doc_path"], x["name"]) for x in rows]))

    @srv.tool(description="List products with a short description.")
    @envelope
    async def products_list() -> dict[str, Any]:
        rows = await b.cypher("MATCH (p:Product) RETURN p.id AS product_id, p.name AS name, p.description AS description, p.doc_path AS doc_path ORDER BY product_id")
        return ok(rows, sources=dedupe_sources([doc_source(x["doc_path"], x["name"]) for x in rows]))

    @srv.tool(description="Get one product: description, core services it is built on (with owners), and customers using it. Accepts ID (PROD-COM) or name.")
    @envelope
    async def products_get(product_id: str) -> dict[str, Any]:
        pid = r.entity(product_id, "Product")
        rows = await b.cypher(
            """MATCH (p:Product {id: $id})
               OPTIONAL MATCH (p)-[bo:BUILT_ON]->(s:Service) OPTIONAL MATCH (t:Team)-[:OWNS]->(s)
               WITH p, collect(DISTINCT {id: s.id, name: s.name, owner_team_id: t.id, listed_in_product_doc: bo.listed_in_product_doc}) AS services
               OPTIONAL MATCH (c:Customer)-[:USES]->(p)
               RETURN p {.*} AS p, services, collect(DISTINCT c {.id, .name}) AS customers""", id=pid)
        row = rows[0]
        services = [s for s in row["services"] if s["id"]]
        data = {"product_id": pid, "name": row["p"]["name"], "description": row["p"].get("description"), "notes": row["p"].get("notes"),
                "core_services": [s for s in services if s["listed_in_product_doc"]],
                "services_claiming_this_product": [s for s in services if not s["listed_in_product_doc"]],
                "customers": row["customers"]}
        return ok(data, sources=[doc_source(row["p"]["doc_path"], row["p"]["name"])])
