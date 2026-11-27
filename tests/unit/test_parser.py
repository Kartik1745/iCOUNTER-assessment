"""KB parser: entity extraction, alias resolution, and edge semantics.

Each expected edge below was traced by hand from the markdown in data/kb.
"""
from pathlib import Path

import pytest

from nexora.kb.aliases import AliasIndex
from nexora.kb.parser import parse_kb

KB = Path(__file__).resolve().parents[2] / "data" / "kb"


@pytest.fixture(scope="module")
def kb():
    return parse_kb(KB)


def edges(kb, rel, src=None, dst=None):
    return {(e.src, e.dst) for e in kb.edges if e.rel == rel and (src is None or e.src == src) and (dst is None or e.dst == dst)}


# ---------------------------------------------------------------- aliases
def test_alias_index_longest_match_and_boundaries():
    idx = AliasIndex.from_catalog(KB / "company" / "entity-catalog.md")
    text = "Customer Profile Service talks to Profile Service; SRE-PRIMARY is a rotation; TEAM-SRE and SRE."
    ids = [m.entity_id for m in idx.find(text)]
    # "Customer Profile Service" must not also produce a second "Profile Service" hit inside it
    assert ids == ["SVC-CUST", "SVC-CUST", "TEAM-SRE", "TEAM-SRE"]


def test_alias_index_knows_all_catalog_ids():
    idx = AliasIndex.from_catalog(KB / "company" / "entity-catalog.md")
    assert len(idx.entity_names) == 31  # 6 teams, 8 services, 3 products, 4 projects, 4 customers, 6 incidents
    assert idx.entity_names["PROJ-APOLLO"] == "Project Apollo"
    assert idx.type_of("INC-1001") == "Incident"


# ---------------------------------------------------------------- entities
def test_entity_counts(kb):
    by_type = {}
    for ent in kb.entities.values():
        by_type[ent.type] = by_type.get(ent.type, 0) + 1
    assert by_type == {
        "Team": 6, "Service": 8, "Product": 3, "Project": 4, "Customer": 4,
        "Incident": 6, "Runbook": 5, "Policy": 3, "OnCallRotation": 6,
    }


def test_project_fields(kb):
    apollo = kb.entities["PROJ-APOLLO"]
    assert apollo.props["status"] == "In progress"
    assert apollo.props["executive_sponsor"] == "Rohan Iyer"
    assert apollo.props["technical_owner"] == "Mei Wong"
    assert apollo.doc_path == "projects/project-apollo.md"
    assert any("Migrate legacy notification workflows" in s for s in apollo.props["scope"])


def test_incident_fields(kb):
    inc = kb.entities["INC-1001"]
    assert inc.props["date"] == "2026-06-14"
    assert inc.props["severity"] == "Sev-1"
    assert "processor-routing configuration" in inc.props["root_cause"]


# ---------------------------------------------------------------- required relationship families (PDF req 5)
def test_employee_team_membership(kb):
    assert ("PERSON:Elena Rao", "TEAM-PAY") in edges(kb, "MEMBER_OF")
    assert ("PERSON:Marcus Chen", "TEAM-PAY") in edges(kb, "MEMBER_OF")
    assert len(edges(kb, "MEMBER_OF")) == 12


def test_team_owns_service_from_service_owner_field(kb):
    assert edges(kb, "OWNS") == {
        ("TEAM-PLAT", "SVC-GW"), ("TEAM-ID", "SVC-ID"), ("TEAM-PAY", "SVC-PAY"),
        ("TEAM-CX", "SVC-ORD"), ("TEAM-CX", "SVC-NOTIFY"), ("TEAM-PLAT", "SVC-SEARCH"),
        ("TEAM-CX", "SVC-CUST"), ("TEAM-PLAT", "SVC-DATA"),
    }


def test_service_dependencies(kb):
    deps = edges(kb, "DEPENDS_ON")
    # bullets
    for d in ["SVC-ID", "SVC-GW", "SVC-ORD", "SVC-DATA"]:
        assert ("SVC-PAY", d) in deps
    # prose "API Gateway depends directly on Identity Service"
    assert ("SVC-GW", "SVC-ID") in deps
    # inverted bullets in identity-service.md: "API Gateway relies on Identity Service"
    assert ("SVC-GW", "SVC-ID") in deps and ("SVC-ORD", "SVC-ID") in deps
    assert ("SVC-ID", "SVC-GW") not in deps
    # Payment <-> Order cycle exists in the KB
    assert ("SVC-ORD", "SVC-PAY") in deps and ("SVC-PAY", "SVC-ORD") in deps
    # Team mentions ("Core Platform infrastructure") never become service dependencies
    assert not any(dst.startswith("TEAM-") for src, dst in deps if src.startswith("SVC-"))
    # incident sentence inside customer-profile Dependencies section is skipped
    assert ("INC-1005", "SVC-DATA") not in deps


def test_project_to_service(kb):
    assert edges(kb, "INVOLVES", src="PROJ-APOLLO") == {
        ("PROJ-APOLLO", "SVC-NOTIFY"), ("PROJ-APOLLO", "SVC-CUST"), ("PROJ-APOLLO", "SVC-GW")}
    assert ("PROJ-APOLLO", "PROJ-ATLAS") in edges(kb, "DEPENDS_ON")
    assert ("PROJ-APOLLO", "SVC-ID") in edges(kb, "DEPENDS_ON")
    assert ("PROJ-MERCURY", "PROJ-ATLAS") in edges(kb, "DEPENDS_ON")


def test_service_to_incident(kb):
    assert ("INC-1001", "SVC-PAY") in edges(kb, "AFFECTED")
    assert len(edges(kb, "AFFECTED")) == 6
    assert ("INC-1001", "PERSON:Sameer Kulkarni") in edges(kb, "COMMANDED_BY")
    assert ("INC-1003", "PERSON:Mei Wong") in edges(kb, "COMMANDED_BY")


def test_customer_product_service(kb):
    assert ("CUST-NORTHSTAR", "PROD-COM") in edges(kb, "USES")
    assert ("CUST-BLUEPEAK", "PROD-BILL") in edges(kb, "USES")
    assert ("PROD-BILL", "SVC-PAY") in edges(kb, "BUILT_ON")
    assert ("INC-1001", "CUST-NORTHSTAR") in edges(kb, "IMPACTED")
    assert ("INC-1001", "CUST-BLUEPEAK") in edges(kb, "IMPACTED")
    assert ("INC-1006", "PROD-BILL") in edges(kb, "IMPACTED")


def test_built_on_marks_claims_only_in_service_doc(kb):
    # customer-profile-service.md says "All three products" but BillingPro's core list omits it
    built = {(e.src, e.dst): e for e in kb.edges if e.rel == "BUILT_ON"}
    assert built[("PROD-BILL", "SVC-PAY")].props["listed_in_product_doc"] is True
    assert built[("PROD-BILL", "SVC-CUST")].props["listed_in_product_doc"] is False


def test_runbooks_apply_to_services(kb):
    assert edges(kb, "APPLIES_TO") == {
        ("RB-PAYMENT-DATABASE-FAILURE", "SVC-PAY"), ("RB-IDENTITY-OUTAGE", "SVC-ID"),
        ("RB-NOTIFICATION-BACKLOG", "SVC-NOTIFY"), ("RB-SEARCH-INDEXING", "SVC-SEARCH")}


def test_conflict_kept_as_weaker_edge(kb):
    mentioned = {(e.src, e.dst): e for e in kb.edges if e.rel == "MENTIONED_AS_INVOLVED"}
    e = mentioned[("TEAM-PAY", "PROJ-APOLLO")]
    assert e.props["source"] == "teams/payments-engineering.md"
    # primary team relationships are not duplicated as "mentioned"
    assert ("TEAM-PAY", "PROJ-MERCURY") not in mentioned
    assert ("PROJ-APOLLO", "TEAM-CX") in edges(kb, "PRIMARY_TEAM")


def test_every_edge_has_source(kb):
    assert all(e.props.get("source") for e in kb.edges)


def test_people_are_the_twelve_named(kb):
    assert len(kb.people) == 12
    assert "Hannah Brooks" in kb.people
