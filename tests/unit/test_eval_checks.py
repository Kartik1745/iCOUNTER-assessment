from pathlib import Path

import yaml

from evals.checks import check_turn

DONE = {"answer": "Payment Service is owned by Payments Engineering [tool:services_get:SVC-PAY].",
        "tool_trace": [{"name": "services_get", "ok": True}], "citations": ["tool:services_get:SVC-PAY"],
        "rejected_citations": [], "pending_actions": []}


def test_passing_turn():
    assert check_turn({"tools_any": ["services_get"], "include": ["payments engineering|core platform"], "cite": True}, DONE) == []


def test_each_rule_reports_failures():
    fails = check_turn({"tools_any": ["graph_blast_radius"], "tools_all": ["docs_search|docs_get"], "include": ["Northstar"],
                        "exclude": ["payment service"], "pending_action": True, "max_tool_calls": 0}, DONE)
    assert len(fails) == 6


def test_rejected_citations_always_fail():
    assert check_turn({}, {**DONE, "rejected_citations": ["doc:fake.md#x"]})


def test_proposed_write_counts_against_tools_none():
    done = {**DONE, "tool_trace": [{"name": "tickets_create", "ok": True, "pending_action": "a1"}], "pending_actions": [{"action_id": "a1"}]}
    assert check_turn({"tools_none": ["tickets_create"]}, done) == ["a write action was proposed but must not be"]


def test_all_case_files_are_well_formed():
    cases = [c for f in sorted(Path("evals/cases").glob("*.yaml")) for c in yaml.safe_load(f.read_text())]
    assert len(cases) >= 30
    assert len({c["id"] for c in cases}) == len(cases)
    allowed = {"tools_any", "tools_all", "tools_none", "include", "exclude", "cite", "pending_action", "max_tool_calls"}
    for c in cases:
        assert c["category"] and c["turns"]
        for t in c["turns"]:
            assert t["message"] and set(t.get("expect", {})) <= allowed, c["id"]
    assert {c["category"] for c in cases} >= {"single_hop", "multi_hop", "rag", "followup", "memory", "hybrid", "failure", "injection", "isolation"}
