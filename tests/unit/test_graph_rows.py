from pathlib import Path

import pytest

from nexora.ingest.graph_builder import graph_rows, load_employees
from nexora.kb.parser import parse_kb

ROOT = Path(__file__).resolve().parents[2]


def test_rows_resolve_people_to_employee_ids_and_have_no_dangling_edges():
    kb = parse_kb(ROOT / "data" / "kb")
    nodes, rels = graph_rows(kb, load_employees(ROOT / "data" / "seed"))
    node_ids = {r["id"] for rows in nodes.values() for r in rows}
    assert len(nodes["Employee"]) == 12
    for rows in rels.values():
        for r in rows:
            assert r["src"] in node_ids and r["dst"] in node_ids
            assert not r["src"].startswith("PERSON:") and not r["dst"].startswith("PERSON:")
    assert {"src": "EMP-002", "dst": "TEAM-PAY"} in [{k: r[k] for k in ("src", "dst")} for r in rels["MEMBER_OF"]]


def test_rows_reject_seed_missing_a_kb_person():
    kb = parse_kb(ROOT / "data" / "kb")
    employees = [e for e in load_employees(ROOT / "data" / "seed") if e["name"] != "Mei Wong"]
    with pytest.raises(ValueError, match="Mei Wong"):
        graph_rows(kb, employees)


def test_node_props_are_neo4j_safe():
    kb = parse_kb(ROOT / "data" / "kb")
    nodes, rels = graph_rows(kb, load_employees(ROOT / "data" / "seed"))
    for rows in list(nodes.values()) + list(rels.values()):
        for r in rows:
            for v in r["props"].values():
                assert isinstance(v, (str, int, float, bool)) or (isinstance(v, list) and all(isinstance(x, str) for x in v))
