"""The synthetic seed must stay consistent with the KB: same people, same IDs, no dangling refs."""
import json
from pathlib import Path

from nexora.kb.parser import parse_kb

ROOT = Path(__file__).resolve().parents[2]
SEED = ROOT / "data" / "seed"
kb = parse_kb(ROOT / "data" / "kb")
load = lambda name: json.loads((SEED / name).read_text())

employees = {e["employee_id"]: e for e in load("employees.json")}
infra = load("infra.json")


def test_employees_are_exactly_the_kb_people_in_the_right_teams():
    assert {e["name"] for e in employees.values()} == set(kb.people)
    member_of = {(e.src.removeprefix("PERSON:"), e.dst) for e in kb.edges if e.rel == "MEMBER_OF"}
    assert {(e["name"], e["team_id"]) for e in employees.values()} == member_of


def test_oncall_rotations_match_kb_and_reference_team_members():
    rotations = {r["rotation_id"]: r for r in load("oncall.json")}
    assert set(rotations) == {eid for eid, ent in kb.entities.items() if ent.type == "OnCallRotation"}
    for r in rotations.values():
        assert kb.entities[r["rotation_id"]].props["team_id"] == r["team_id"]
        for k in ("primary_employee_id", "secondary_employee_id"):
            assert employees[r[k]]["team_id"] == r["team_id"]


def test_tickets_reference_existing_entities():
    for t in load("tickets.json"):
        assert t["team_id"] in kb.entities
        assert all(s in kb.entities and kb.entities[s].type == "Service" for s in t["service_ids"])
        assert t["incident_id"] is None or kb.entities[t["incident_id"]].type == "Incident"
        assert t["project_id"] is None or kb.entities[t["project_id"]].type == "Project"
        assert t["assignee_id"] in employees and t["reporter_id"] in employees
        assert t["status"] in {"open", "in_progress", "blocked", "done"}


def test_every_incident_has_follow_up_tickets():
    incidents = {t["incident_id"] for t in load("tickets.json") if t["incident_id"]}
    assert incidents == {eid for eid, ent in kb.entities.items() if ent.type == "Incident"}


def test_infra_references_are_valid():
    clusters = {c["cluster_id"]: c for c in infra["clusters"]}
    services = {eid for eid, ent in kb.entities.items() if ent.type == "Service"}
    assert {c["service_id"] for c in clusters.values()} == services
    for d in infra["deployments"]:
        assert d["cluster_id"] in clusters and clusters[d["cluster_id"]]["service_id"] == d["service_id"]
        assert d["deployed_by"] in employees or d["deployed_by"] == "automation"
        assert d["related_incident_id"] is None or d["related_incident_id"] in kb.entities
    for c in infra["certificates"]:
        assert clusters[c["cluster_id"]]["service_id"] == c["service_id"]
    assert {h["service_id"] for h in infra["service_health"]} == services


def test_incident_deployments_match_incident_primary_service():
    affected = {e.src: e.dst for e in kb.edges if e.rel == "AFFECTED"}
    for d in infra["deployments"]:
        if d["related_incident_id"]:
            assert affected[d["related_incident_id"]] == d["service_id"]
