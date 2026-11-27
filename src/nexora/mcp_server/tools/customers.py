"""Customers domain (graph-backed)."""
from __future__ import annotations

from typing import Any

from nexora.mcp_server.common import Backends, Resolver, dedupe_sources, doc_source
from nexora.mcp_server.envelope import ok


def register(srv, b: Backends, r: Resolver, envelope) -> None:
    @srv.tool(description="List customers with the products they use.")
    @envelope
    async def customers_list() -> dict[str, Any]:
        rows = await b.cypher(
            """MATCH (c:Customer) OPTIONAL MATCH (c)-[:USES]->(p:Product)
               RETURN c.id AS customer_id, c.name AS name, collect(p.id) AS products, c.doc_path AS doc_path ORDER BY customer_id""")
        return ok(rows, sources=dedupe_sources([doc_source(x["doc_path"], x["name"]) for x in rows]))

    @srv.tool(description="Get one customer: description, operational notes, products, important services, and incidents that impacted them. Accepts ID (CUST-NORTHSTAR) or name.")
    @envelope
    async def customers_get(customer_id: str) -> dict[str, Any]:
        cid = r.entity(customer_id, "Customer")
        rows = await b.cypher(
            """MATCH (c:Customer {id: $id})
               OPTIONAL MATCH (c)-[:USES]->(p:Product)
               OPTIONAL MATCH (c)-[:RELIES_ON]->(s:Service)
               OPTIONAL MATCH (i:Incident)-[im:IMPACTED]->(c)
               RETURN c {.*} AS c, collect(DISTINCT p {.id, .name}) AS products, collect(DISTINCT s {.id, .name}) AS services,
                      collect(DISTINCT {id: i.id, name: i.name, date: i.date, severity: i.severity, kb_statement: im.note}) AS incidents""", id=cid)
        row = rows[0]
        c = row["c"]
        data = {"customer_id": cid, "name": c["name"], "description": c.get("description"), "operational_notes": c.get("operational_notes"),
                "products": row["products"], "important_services": row["services"],
                "related_incidents": [i for i in row["incidents"] if i["id"]]}
        return ok(data, sources=[doc_source(c["doc_path"], c["name"])])

    @srv.tool(description="All services a customer depends on: via the products they use (product core services) and services the customer doc lists as important, each with owner team.")
    @envelope
    async def customers_get_services(customer_id: str) -> dict[str, Any]:
        cid = r.entity(customer_id, "Customer")
        rows = await b.cypher(
            """MATCH (c:Customer {id: $id})
               CALL (c) {
                 MATCH (c)-[:USES]->(p:Product)-[bo:BUILT_ON]->(s:Service) WHERE bo.listed_in_product_doc
                 RETURN s, 'core service of ' + p.name AS via
                 UNION
                 MATCH (c)-[:RELIES_ON]->(s:Service) RETURN s, 'listed as important in customer doc' AS via
               }
               OPTIONAL MATCH (t:Team)-[:OWNS]->(s)
               RETURN s.id AS service_id, s.name AS service, collect(DISTINCT via) AS via, t.id AS owner_team_id, t.name AS owner_team,
                      c.doc_path AS doc_path ORDER BY service_id""", id=cid)
        return ok({"customer_id": cid, "services": [{k: v for k, v in x.items() if k != "doc_path"} for x in rows]},
                  sources=[doc_source(rows[0]["doc_path"])] if rows else [])

    @srv.tool(description="Incidents relevant to a customer: those that directly impacted them, and those that impacted a product they use (labelled 'via product').")
    @envelope
    async def customers_get_incidents(customer_id: str) -> dict[str, Any]:
        cid = r.entity(customer_id, "Customer")
        direct = await b.cypher(
            """MATCH (i:Incident)-[im:IMPACTED]->(c:Customer {id: $id})
               RETURN i.id AS incident_id, i.name AS name, i.date AS date, i.severity AS severity, im.note AS kb_statement, i.doc_path AS doc_path
               ORDER BY date DESC""", id=cid)
        via = await b.cypher(
            """MATCH (c:Customer {id: $id})-[:USES]->(p:Product)<-[im:IMPACTED]-(i:Incident)
               WHERE NOT (i)-[:IMPACTED]->(c)
               RETURN i.id AS incident_id, i.name AS name, i.date AS date, i.severity AS severity, p.name AS via_product,
                      im.note AS kb_statement, i.doc_path AS doc_path ORDER BY date DESC""", id=cid)
        return ok({"customer_id": cid, "directly_impacted_by": direct, "impacted_via_product": via},
                  sources=dedupe_sources([doc_source(x["doc_path"], x["incident_id"]) for x in direct + via]))
