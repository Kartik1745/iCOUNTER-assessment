"""Graph domain: parameterized multi-hop queries over the knowledge graph. No model-written Cypher.

Variable-length depths are validated ints inlined into the query (Cypher cannot parameterize them).
Paths never revisit a node, so the KB's dependency cycles (e.g. Payment <-> Order) are safe.
"""
from __future__ import annotations

from typing import Any, Literal

from nexora.kb.aliases import type_of
from nexora.mcp_server.common import Backends, Resolver, clamp, dedupe_sources, doc_source
from nexora.mcp_server.envelope import ToolError, ok

SIMPLE_PATH = "all(n IN nodes(p) WHERE single(m IN nodes(p) WHERE m = n))"


def register(srv, b: Backends, r: Resolver, envelope) -> None:
    async def resolve_any(value: str) -> tuple[str, str]:
        v = (value or "").strip()
        for typ in ("Service", "Team", "Project", "Customer", "Product", "Incident"):
            try:
                return r.entity(v, typ), typ
            except ToolError:
                pass
        rows = await b.cypher("MATCH (n:Entity) WHERE n.id = toUpper($v) OR toLower(n.name) = toLower($v) RETURN n.id AS id, n.type AS type LIMIT 1", v=v)
        if rows:
            return rows[0]["id"], rows[0]["type"]
        raise ToolError("not_found", f"No entity matches '{value}'.")

    async def _chain(sid: str, direction: str, depth: int) -> list[dict]:
        pattern = (f"p = (s:Service {{id: $id}})-[:DEPENDS_ON*1..{depth}]->(x:Service)" if direction == "upstream"
                   else f"p = (x:Service)-[:DEPENDS_ON*1..{depth}]->(s:Service {{id: $id}})")
        rows = await b.cypher(
            f"""MATCH {pattern} WHERE {SIMPLE_PATH} AND x <> s
                WITH x, min(length(p)) AS hops, collect(p) AS ps
                WITH x, hops, [q IN ps WHERE length(q) = hops][0] AS sp
                OPTIONAL MATCH (t:Team)-[:OWNS]->(x)
                RETURN x.id AS service_id, x.name AS service, hops, t.id AS owner_team_id, t.name AS owner_team,
                       [n IN nodes(sp) | n.id] AS path, [rel IN relationships(sp) | rel.source] AS path_sources
                ORDER BY hops, service_id""", id=sid)
        return rows

    @srv.tool(description=(
        "Multi-hop service dependency chain with the owning team of every service. direction='upstream' = everything this service "
        "(transitively) depends on; 'downstream' = everything that (transitively) depends on it. max_depth 1-5 (default 3)."))
    @envelope
    async def graph_dependency_chain(service_id: str, direction: Literal["upstream", "downstream"] = "upstream", max_depth: int = 3) -> dict[str, Any]:
        sid = r.entity(service_id, "Service")
        rows = await _chain(sid, direction, clamp(max_depth, 1, 5))
        return ok({"service_id": sid, "direction": direction, "services": rows},
                  sources=dedupe_sources([doc_source(s) for x in rows for s in x["path_sources"]]))

    @srv.tool(description=(
        "Blast radius of a service degrading: services that depend on it (direct and transitive), products built on any affected "
        "service, customers using those products or relying on those services, and the owning teams. Use for 'if X goes down, who is affected?'"))
    @envelope
    async def graph_blast_radius(service_id: str, max_depth: int = 3) -> dict[str, Any]:
        sid = r.entity(service_id, "Service")
        dependents = await _chain(sid, "downstream", clamp(max_depth, 1, 5))
        affected = [sid] + [x["service_id"] for x in dependents]
        products = await b.cypher(
            """MATCH (p:Product)-[bo:BUILT_ON]->(s:Service) WHERE s.id IN $ids
               RETURN p.id AS product_id, p.name AS product, collect(DISTINCT s.id) AS via_services,
                      any(x IN collect(bo.listed_in_product_doc AND s.id = $sid) WHERE x) AS directly_built_on_service,
                      p.doc_path AS doc_path ORDER BY product_id""", ids=affected, sid=sid)
        customers = await b.cypher(
            """MATCH (c:Customer) WHERE EXISTS { MATCH (c)-[:USES]->(:Product)-[:BUILT_ON]->(s:Service) WHERE s.id IN $ids }
                                     OR EXISTS { MATCH (c)-[:RELIES_ON]->(s:Service) WHERE s.id IN $ids }
               OPTIONAL MATCH (c)-[:RELIES_ON]->(d:Service {id: $sid})
               RETURN c.id AS customer_id, c.name AS customer, d IS NOT NULL AS lists_service_as_important, c.doc_path AS doc_path
               ORDER BY customer_id""", ids=affected, sid=sid)
        owner = await b.cypher("MATCH (t:Team)-[:OWNS]->(s:Service {id: $id}) RETURN t.id AS team_id, t.name AS team, t.oncall_rotation AS oncall_rotation", id=sid)
        data = {"service_id": sid, "owner_team": owner[0] if owner else None,
                "dependent_services": dependents,
                "products": [{k: v for k, v in x.items() if k != "doc_path"} for x in products],
                "customers": [{k: v for k, v in x.items() if k != "doc_path"} for x in customers],
                "note": "Derived from KB dependency edges; transitive impact is potential, not observed."}
        srcs = [doc_source(s) for x in dependents for s in x["path_sources"]] + [doc_source(x["doc_path"]) for x in products + customers]
        return ok(data, sources=dedupe_sources(srcs))

    @srv.tool(description=(
        "Ownership chain for an employee, team, service or project, e.g. Employee -> Team -> owned Services -> their dependencies "
        "(with each dependency's owner). For a service: owner team, its people and on-call rotation. Accepts IDs or names."))
    @envelope
    async def graph_ownership_chain(entity_id: str) -> dict[str, Any]:
        eid, typ = await resolve_any(entity_id)
        if typ == "Employee":
            rows = await b.cypher(
                """MATCH (e:Employee {id: $id})-[m:MEMBER_OF]->(t:Team)
                   OPTIONAL MATCH (t)-[:OWNS]->(s:Service) OPTIONAL MATCH (s)-[:DEPENDS_ON]->(d:Service) OPTIONAL MATCH (dt:Team)-[:OWNS]->(d)
                   RETURN e.name AS employee, m.role AS role, t.id AS team_id, t.name AS team, s.id AS service_id, s.name AS service,
                          collect(DISTINCT {id: d.id, name: d.name, owner_team_id: dt.id}) AS dependencies, t.doc_path AS doc_path""", id=eid)
        elif typ == "Team" or typ == "Service":
            team_match = "MATCH (t:Team {id: $id})" if typ == "Team" else "MATCH (t:Team)-[:OWNS]->(:Service {id: $id})"
            rows = await b.cypher(
                f"""{team_match}
                    OPTIONAL MATCH (e:Employee)-[m:MEMBER_OF]->(t)
                    WITH t, collect(DISTINCT {{id: e.id, name: e.name, role: m.role}}) AS people
                    OPTIONAL MATCH (t)-[:OWNS]->(s:Service) WHERE $typ = 'Team' OR s.id = $id
                    OPTIONAL MATCH (s)-[:DEPENDS_ON]->(d:Service) OPTIONAL MATCH (dt:Team)-[:OWNS]->(d)
                    RETURN t.id AS team_id, t.name AS team, t.oncall_rotation AS oncall_rotation, people, s.id AS service_id, s.name AS service,
                           collect(DISTINCT {{id: d.id, name: d.name, owner_team_id: dt.id}}) AS dependencies, t.doc_path AS doc_path""", id=eid, typ=typ)
        elif typ == "Project":
            rows = await b.cypher(
                """MATCH (p:Project {id: $id}) OPTIONAL MATCH (p)-[:PRIMARY_TEAM]->(t:Team)
                   OPTIONAL MATCH (x:Employee)-[rel:SPONSORS|TECH_OWNER_OF]->(p)
                   WITH p, t, collect(DISTINCT {id: x.id, name: x.name, role: type(rel)}) AS people
                   OPTIONAL MATCH (p)-[:INVOLVES]->(s:Service) OPTIONAL MATCH (st:Team)-[:OWNS]->(s)
                   RETURN p.name AS project, t.id AS team_id, t.name AS team, people,
                          collect(DISTINCT {id: s.id, name: s.name, owner_team_id: st.id}) AS services, p.doc_path AS doc_path""", id=eid)
        else:
            raise ToolError("invalid_args", f"Ownership chains are available for employees, teams, services and projects, not {typ}.")
        for row in rows:
            for key in ("dependencies", "people", "services"):
                if key in row:
                    row[key] = [x for x in row[key] if x.get("id")]
        return ok({"entity_id": eid, "entity_type": typ, "chain": [{k: v for k, v in x.items() if k != "doc_path"} for x in rows]},
                  sources=dedupe_sources([doc_source(x.get("doc_path")) for x in rows]))

    @srv.tool(description="Shortest relationship paths between any two entities (IDs or names), up to max_depth hops (1-6, default 4). Explains how two things are connected.")
    @envelope
    async def graph_path_between(from_entity: str, to_entity: str, max_depth: int = 4) -> dict[str, Any]:
        a, _ = await resolve_any(from_entity)
        z, _ = await resolve_any(to_entity)
        if a == z:
            raise ToolError("invalid_args", "from_entity and to_entity are the same.")
        depth = clamp(max_depth, 1, 6)
        rows = await b.cypher(
            f"""MATCH (a:Entity {{id: $a}}), (z:Entity {{id: $z}})
                MATCH p = allShortestPaths((a)-[*..{depth}]-(z))
                RETURN [n IN nodes(p) | {{id: n.id, name: n.name, type: n.type}}] AS nodes,
                       [rel IN relationships(p) | {{type: type(rel), from: startNode(rel).id, to: endNode(rel).id, source: rel.source}}] AS relationships
                LIMIT 5""", a=a, z=z)
        if not rows:
            return ok({"from": a, "to": z, "paths": []}, warnings=[f"No path within {depth} hops."])
        return ok({"from": a, "to": z, "paths": rows},
                  sources=dedupe_sources([doc_source(rel["source"]) for x in rows for rel in x["relationships"]]))
