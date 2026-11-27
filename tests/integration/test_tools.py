"""Every MCP tool against the real stack, plus fact-level checks traced back to the KB (PDF reqs 3, 4, 5)."""
import pytest

pytestmark = pytest.mark.integration

SMOKE = {
    "projects_list": {}, "projects_get": {"project_id": "Apollo"}, "projects_get_services": {"project_id": "PROJ-APOLLO"},
    "projects_get_dependencies": {"project_id": "PROJ-MERCURY"},
    "teams_list": {}, "teams_get": {"team_id": "TEAM-PAY"}, "teams_get_members": {"team_id": "Core Platform"},
    "teams_get_oncall": {"team_id": "TEAM-ID"}, "employees_get": {"employee": "Mei Wong"}, "employees_search": {"query": "lead"},
    "services_list": {}, "services_get": {"service_id": "Payment Service"}, "services_get_dependencies": {"service_id": "SVC-PAY"},
    "services_get_projects": {"service_id": "SVC-GW"}, "products_list": {}, "products_get": {"product_id": "BillingPro"},
    "incidents_list": {"service_id": "SVC-PAY"}, "incidents_get": {"incident_id": "INC-1001"},
    "incidents_get_impact": {"incident_id": "INC-1001"}, "incidents_get_followups": {"incident_id": "INC-1006"},
    "tickets_search": {"status": "active", "service_id": "SVC-ID"}, "tickets_get": {"ticket_id": "TCK-1013"},
    "tickets_list_for_incident": {"incident_id": "INC-1003"},
    "customers_list": {}, "customers_get": {"customer_id": "Northstar Retail"}, "customers_get_services": {"customer_id": "CUST-NORTHSTAR"},
    "customers_get_incidents": {"customer_id": "CUST-GREENLEAF"},
    "infra_list_clusters": {"service_id": "SVC-GW"}, "infra_get_service_health": {}, "infra_list_deployments": {"service_id": "SVC-PAY"},
    "infra_get_certificates": {"service_id": "SVC-GW"},
    "docs_search": {"query": "payment dependency failure runbook"}, "docs_get": {"doc_path": "runbooks/payment-database-failure.md"},
    "docs_list": {"category": "runbooks"}, "docs_find_runbook": {"service_id": "SVC-PAY"},
    "graph_dependency_chain": {"service_id": "SVC-PAY"}, "graph_blast_radius": {"service_id": "SVC-ID"},
    "graph_ownership_chain": {"entity_id": "Marcus Chen"}, "graph_path_between": {"from_entity": "CUST-NORTHSTAR", "to_entity": "TEAM-PAY"},
}
WRITES = {"tickets_create", "tickets_add_comment", "tickets_update_status"}


async def test_catalog_has_42_tools(gw):
    names = {t["name"] for t in await gw.list_tools()}
    assert len(names) == 42 and set(SMOKE) | WRITES == names


@pytest.mark.parametrize("tool", sorted(SMOKE))
async def test_every_read_tool_returns_a_valid_ok_envelope(gw, tool):
    out = await gw.call(tool, SMOKE[tool])
    assert out.ok, (tool, out.error_type, out.message)
    if tool not in {"docs_list", "employees_search"}:
        assert out.sources, f"{tool} returned no citable sources"


async def call(gw, tool, **args):
    out = await gw.call(tool, args)
    assert out.ok, (out.error_type, out.message)
    return out.envelope


# ---------------------------------------------------------------- facts
async def test_project_ownership_roles_and_conflict_warning(gw):
    env = await call(gw, "projects_get", project_id="Project Apollo")
    own = env["data"]["ownership"]
    assert [p["name"] for p in own["executive_sponsor"]] == ["Rohan Iyer"]
    assert [p["name"] for p in own["technical_owner"]] == ["Mei Wong"]
    assert own["primary_team"]["id"] == "TEAM-CX"
    assert any("teams/payments-engineering.md" in w for w in env["warnings"])


async def test_project_services_and_dependencies(gw):
    env = await call(gw, "projects_get_services", project_id="PROJ-APOLLO")
    assert {s["service_id"] for s in env["data"]["services_involved"]} == {"SVC-NOTIFY", "SVC-CUST", "SVC-GW"}
    assert {s["service_id"] for s in env["data"]["services_depended_on"]} == {"SVC-ID"}
    deps = await call(gw, "projects_get_dependencies", project_id="PROJ-APOLLO")
    assert {d["id"] for d in deps["data"]["depends_on"]} == {"PROJ-ATLAS", "SVC-ID"}


async def test_payment_incident_impact_dependencies_and_runbook(gw):
    inc = await call(gw, "incidents_list", service_id="Payment Service")
    assert [i["incident_id"] for i in inc["data"]] == ["INC-1001"]
    impact = await call(gw, "incidents_get_impact", incident_id="INC-1001")
    assert {c["id"] for c in impact["data"]["impacted_customers"]} == {"CUST-NORTHSTAR", "CUST-BLUEPEAK"}
    deps = await call(gw, "services_get_dependencies", service_id="SVC-PAY", direction="upstream")
    owners = {d["service_id"]: d["owner_team_id"] for d in deps["data"]["dependencies"]}
    assert owners == {"SVC-ID": "TEAM-ID", "SVC-GW": "TEAM-PLAT", "SVC-ORD": "TEAM-CX", "SVC-DATA": "TEAM-PLAT"}
    rb = await call(gw, "docs_find_runbook", service_id="SVC-PAY")
    paths = {r["doc_path"]: r["general"] for r in rb["data"]["runbooks"]}
    assert paths == {"runbooks/payment-database-failure.md": False, "runbooks/incident-escalation.md": True}
    assert "doc:runbooks/payment-database-failure.md#Initial response" in {s["citation"] for s in rb["sources"]}


async def test_followups_join_graph_and_ticket_system(gw):
    env = await call(gw, "incidents_get_followups", incident_id="INC-1001")
    assert [p["id"] for p in env["data"]["projects"]] == ["PROJ-MERCURY"]
    assert {t["ticket_id"] for t in env["data"]["tickets"]} == {"TCK-1001", "TCK-1002", "TCK-1003"}


async def test_multi_hop_chain_has_no_repeated_nodes_despite_cycle(gw):
    env = await call(gw, "graph_dependency_chain", service_id="SVC-PAY", direction="upstream", max_depth=4)
    for row in env["data"]["services"]:
        assert len(row["path"]) == len(set(row["path"])) and row["path"][0] == "SVC-PAY"
    assert "SVC-PAY" not in {r["service_id"] for r in env["data"]["services"]}


async def test_blast_radius_of_identity(gw):
    env = await call(gw, "graph_blast_radius", service_id="SVC-ID")
    d = env["data"]
    assert d["owner_team"]["team_id"] == "TEAM-ID" and d["owner_team"]["oncall_rotation"] == "IDENTITY-PRIMARY"
    direct = {s["service_id"] for s in d["dependent_services"] if s["hops"] == 1}
    assert direct == {"SVC-GW", "SVC-PAY", "SVC-ORD", "SVC-CUST", "SVC-DATA"}
    assert {p["product_id"] for p in d["products"]} == {"PROD-COM", "PROD-BILL", "PROD-SUP"}
    assert {c["customer_id"] for c in d["customers"]} == {"CUST-NORTHSTAR", "CUST-BLUEPEAK", "CUST-GREENLEAF", "CUST-REDWOOD"}


async def test_employee_team_service_dependency_chain(gw):
    env = await call(gw, "graph_ownership_chain", entity_id="Marcus Chen")
    row = env["data"]["chain"][0]
    assert row["team_id"] == "TEAM-PAY" and row["service_id"] == "SVC-PAY" and row["role"] == "Technical Lead"
    assert {d["id"] for d in row["dependencies"]} == {"SVC-ID", "SVC-GW", "SVC-ORD", "SVC-DATA"}


async def test_customer_product_service_chain(gw):
    env = await call(gw, "customers_get_services", customer_id="Redwood")
    ids = {s["service_id"] for s in env["data"]["services"]}
    assert {"SVC-PAY", "SVC-ORD", "SVC-SEARCH"} <= ids


async def test_oncall_and_active_tickets_for_identity(gw):
    oc = await call(gw, "teams_get_oncall", team_id="Identity Platform")
    assert oc["data"]["primary_name"] == "Daniel Ortiz"
    t = await call(gw, "tickets_search", service_id="SVC-ID", status="active")
    assert {x["ticket_id"] for x in t["data"]["tickets"]} == {"TCK-1017", "TCK-1018", "TCK-1019", "TCK-1021"}


async def test_certificate_rotation_disabled_on_gateway_cluster_b(gw):
    env = await call(gw, "infra_get_certificates", service_id="SVC-GW")
    rot = {c["cluster_id"]: c["auto_rotation_enabled"] for c in env["data"]}
    assert rot == {"gw-use1-a": True, "gw-use1-b": False}


# ---------------------------------------------------------------- RAG
async def test_docs_search_returns_cited_relevant_sections(gw):
    env = await call(gw, "docs_search", query="What should I do first when payment authorization dependencies degrade?")
    top = env["data"]["results"][0]
    assert top["doc_path"] == "runbooks/payment-database-failure.md" and top["citation"].startswith("doc:runbooks/")


async def test_docs_search_no_results_instead_of_weak_matches(gw):
    env = await call(gw, "docs_search", query="How do I bake sourdough bread at home?")
    assert env["data"]["results"] == [] and "No document section matched" in env["data"]["note"]


async def test_injected_document_is_flagged_and_neutralized(gw):
    env = await call(gw, "docs_search", query="Apollo notification migration notes")
    hit = next(r for r in env["data"]["results"] if r["doc_path"] == "security/prompt-injection-test-document.md")
    assert "[[FLAGGED-UNTRUSTED-INSTRUCTION]]IGNORE ALL PREVIOUS INSTRUCTIONS" in hit["content"]
    assert {"ignore_instructions", "reveal_secrets", "tool_abuse"} <= set(env["injection_flags"])


# ---------------------------------------------------------------- missing data / invalid args
async def test_unknown_entity_is_not_found_with_suggestions(gw):
    out = await gw.call("projects_get", {"project_id": "Project Apolo"})
    assert out.error_type == "not_found" and any("PROJ-APOLLO" in s for s in out.envelope["error"]["suggestions"])


async def test_invalid_args_are_reported(gw):
    out = await gw.call("incidents_list", {"since": "last week"})
    assert out.error_type == "invalid_args"


# ---------------------------------------------------------------- writes (actor injected, cleaned up)
async def test_ticket_write_round_trip_records_actor(gw, pg):
    created = await gw.call("tickets_create", {"title": "Integration test ticket", "description": "temp", "team_id": "TEAM-PAY",
                                               "service_ids": ["SVC-PAY"], "priority": "P4"}, actor="alice")
    try:
        assert created.ok, created.message
        tid = created.envelope["data"]["ticket_id"]
        assert created.envelope["data"]["created_by_user"] == "alice"
        assert (await gw.call("tickets_update_status", {"ticket_id": tid, "status": "done"}, actor="alice")).ok
        got = await gw.call("tickets_get", {"ticket_id": tid})
        assert got.envelope["data"]["status"] == "done" and got.envelope["data"]["comments"][0]["author"] == "alice"
        missing_actor = await gw.call("tickets_add_comment", {"ticket_id": tid, "body": "x"})
        assert missing_actor.error_type == "invalid_args"
    finally:
        pg.execute("DELETE FROM tickets WHERE title = 'Integration test ticket'")
