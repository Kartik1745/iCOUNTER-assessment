"""Build the Neo4j knowledge graph from the parsed KB + employee seed.

Deterministic and idempotent: the graph is rebuilt from scratch on every run. Labels and
relationship types come from fixed allowlists (they cannot be Cypher parameters).
"""
from __future__ import annotations

import json
from pathlib import Path

from nexora.kb.parser import ParsedKB

NODE_LABELS = {"Team", "Service", "Product", "Project", "Customer", "Incident", "Runbook", "Policy", "OnCallRotation", "Employee"}
REL_TYPES = {
    "MEMBER_OF", "OWNS", "DEPENDS_ON", "INVOLVES", "PRIMARY_TEAM", "TECH_OWNER_OF", "SPONSORS", "AFFECTED",
    "IMPACTED", "COMMANDED_BY", "USES", "BUILT_ON", "RELIES_ON", "APPLIES_TO", "HAS_ROTATION",
    "MENTIONED_AS_INVOLVED", "OWNER_TEAM", "FOLLOW_UP_IN", "OWNS_POLICY",
}


def _clean(props: dict) -> dict:
    out = {}
    for k, v in props.items():
        if v is None or v == "" or v == []:
            continue
        if isinstance(v, (str, int, float, bool)) or (isinstance(v, list) and all(isinstance(x, str) for x in v)):
            out[k] = v
        else:
            out[k] = json.dumps(v)
    return out


def graph_rows(kb: ParsedKB, employees: list[dict]) -> tuple[dict[str, list[dict]], dict[str, list[dict]]]:
    """Return ({label: [node rows]}, {rel_type: [edge rows]}) ready for UNWIND."""
    by_name = {e["name"]: e for e in employees}
    missing = set(kb.people) - set(by_name)
    if missing:
        raise ValueError(f"KB people missing from employee seed: {sorted(missing)}")

    nodes: dict[str, list[dict]] = {}
    for ent in kb.entities.values():
        nodes.setdefault(ent.type, []).append(
            {"id": ent.id, "props": _clean({**ent.props, "name": ent.name, "type": ent.type, "doc_path": ent.doc_path})})
    for e in employees:
        nodes.setdefault("Employee", []).append({"id": e["employee_id"], "props": _clean({
            "name": e["name"], "type": "Employee", "title": e["title"], "email": e["email"],
            "team_id": e["team_id"], "location": e["location"], "doc_path": "data/seed/employees.json",
            "kb_roles": kb.people.get(e["name"], {}).get("roles", [])})})

    def resolve(ref: str) -> str:
        return by_name[ref.removeprefix("PERSON:")]["employee_id"] if ref.startswith("PERSON:") else ref

    rels: dict[str, list[dict]] = {}
    for edge in kb.edges:
        rels.setdefault(edge.rel, []).append({"src": resolve(edge.src), "dst": resolve(edge.dst), "props": _clean(edge.props)})
    assert set(nodes) <= NODE_LABELS and set(rels) <= REL_TYPES
    return nodes, rels


def build_graph(driver, kb: ParsedKB, employees: list[dict]) -> dict[str, int]:
    nodes, rels = graph_rows(kb, employees)
    with driver.session() as s:
        s.run("MATCH (n) DETACH DELETE n").consume()
        s.run("CREATE CONSTRAINT entity_id IF NOT EXISTS FOR (n:Entity) REQUIRE n.id IS UNIQUE").consume()
        for label, rows in nodes.items():
            assert label in NODE_LABELS
            s.run(f"UNWIND $rows AS row MERGE (n:Entity {{id: row.id}}) SET n:{label}, n += row.props", rows=rows).consume()
        for rel, rows in rels.items():
            assert rel in REL_TYPES
            res = s.run(
                f"UNWIND $rows AS row MATCH (a:Entity {{id: row.src}}), (b:Entity {{id: row.dst}}) "
                f"MERGE (a)-[r:{rel}]->(b) SET r += row.props RETURN count(r) AS c", rows=rows).single()
            if res["c"] != len(rows):
                raise RuntimeError(f"{rel}: created {res['c']} of {len(rows)} edges (dangling endpoint)")
        counts = s.run("MATCH (n:Entity) WITH count(n) AS n MATCH ()-[r]->() RETURN n, count(r) AS r").single()
    return {"nodes": counts["n"], "relationships": counts["r"]}


def load_employees(seed_dir: Path) -> list[dict]:
    return json.loads((seed_dir / "employees.json").read_text())
