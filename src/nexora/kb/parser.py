"""Deterministic parser: Nexora KB markdown -> entities + typed relationships.

Structured fields (`**Owner:** ...`) and section bullets are the primary signal; a small set of
sentence rules handles the prose inside "Dependencies" sections. Every edge records the doc it
came from (`source`) so graph answers can be cited.

Canonical-source rule (user decision): an entity's own doc is canonical for its relationships.
Contradicting claims elsewhere are kept as weaker edges (MENTIONED_AS_INVOLVED, or BUILT_ON with
listed_in_product_doc=False) rather than dropped or silently merged.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from nexora.kb.aliases import AliasIndex, type_of

DEP_VERB = re.compile(r"\b(relies on|rely on|uses|use|consumes|consume|depends on|depend on|receive traffic through)\b")
FIELD = re.compile(r"^\*\*(.+?):\*\*\s*(.+)$")
SHORT_SERVICE_TITLES = {
    "Payment": "SVC-PAY", "Identity": "SVC-ID", "Notification": "SVC-NOTIFY", "Search": "SVC-SEARCH",
    "Order": "SVC-ORD", "Gateway": "SVC-GW", "Customer Profile": "SVC-CUST", "Data Platform": "SVC-DATA",
}


@dataclass
class Section:
    heading: str
    body: str

    @property
    def bullets(self) -> list[str]:
        return [ln.strip()[2:].strip() for ln in self.body.splitlines() if ln.strip().startswith(("- ", "* "))]

    @property
    def items(self) -> list[str]:
        """Bullets plus sentences of non-bullet paragraphs."""
        out = list(self.bullets)
        prose = "\n".join(ln for ln in self.body.splitlines() if not ln.strip().startswith(("- ", "* ")))
        out.extend(sentences(prose))
        return out


@dataclass
class MdDoc:
    path: str  # relative to KB root, e.g. "services/payment-service.md"
    title: str
    preamble: str
    fields: dict[str, str]
    sections: list[Section]

    def section(self, *names: str) -> Section | None:
        for s in self.sections:
            if s.heading.lower() in {n.lower() for n in names}:
                return s
        return None

    @property
    def description(self) -> str:
        paras = [p.strip() for p in self.preamble.split("\n\n") if p.strip() and not p.strip().startswith("**")]
        return paras[0] if paras else ""


@dataclass
class Entity:
    id: str
    type: str
    name: str
    doc_path: str
    props: dict = field(default_factory=dict)


@dataclass
class Edge:
    src: str
    rel: str
    dst: str
    props: dict = field(default_factory=dict)


@dataclass
class ParsedKB:
    entities: dict[str, Entity] = field(default_factory=dict)
    edges: list[Edge] = field(default_factory=list)
    people: dict[str, dict] = field(default_factory=dict)  # name -> {"roles": [...], "sources": [...]}
    docs: dict[str, MdDoc] = field(default_factory=dict)
    _edge_index: dict[tuple[str, str, str], Edge] = field(default_factory=dict)

    def add_edge(self, src: str, rel: str, dst: str, source: str, **props) -> Edge:
        key = (src, rel, dst)
        if key in self._edge_index:
            e = self._edge_index[key]
            if source not in e.props["sources"]:
                e.props["sources"].append(source)
            for k, v in props.items():
                e.props.setdefault(k, v)
            return e
        e = Edge(src, rel, dst, {"source": source, "sources": [source], **props})
        self._edge_index[key] = e
        self.edges.append(e)
        return e

    def add_person(self, name: str, role: str, source: str) -> str:
        p = self.people.setdefault(name, {"roles": [], "sources": []})
        if role not in p["roles"]:
            p["roles"].append(role)
        if source not in p["sources"]:
            p["sources"].append(source)
        return f"PERSON:{name}"


# ---------------------------------------------------------------- markdown helpers
def sentences(text: str) -> list[str]:
    flat = " ".join(ln.strip() for ln in text.splitlines() if ln.strip() and not ln.strip().startswith("```"))
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+", flat) if s.strip()]


def parse_markdown(path: Path, root: Path) -> MdDoc:
    lines = path.read_text().splitlines()
    title, preamble, sections, current, buf = "", [], [], None, []
    for ln in lines:
        if ln.startswith("# ") and not title:
            title = ln[2:].strip()
            continue
        m = re.match(r"^(#{2,4})\s+(.+)$", ln)
        if m:
            if current is None:
                preamble = buf
            else:
                sections.append(Section(current, "\n".join(buf).strip()))
            current, buf = m.group(2).strip(), []
            continue
        buf.append(ln)
    if current is None:
        preamble = buf
    else:
        sections.append(Section(current, "\n".join(buf).strip()))
    pre = "\n".join(preamble).strip()
    fields = {}
    for ln in pre.splitlines():
        fm = FIELD.match(ln.strip())
        if fm:
            fields[fm.group(1).strip().lower()] = fm.group(2).strip()
    return MdDoc(str(path.relative_to(root)), title, pre, fields, sections)


def title_id_and_name(title: str) -> tuple[str, str]:
    left, _, right = title.partition(" — ")
    return left.strip(), right.strip()


def person_name(value: str) -> str:
    return value.split("(")[0].strip()


# ---------------------------------------------------------------- per-type parsers
class _Parser:
    def __init__(self, root: Path):
        self.root = root
        self.idx = AliasIndex.from_catalog(root / "company" / "entity-catalog.md")
        self.kb = ParsedKB()

    def add_entity(self, eid: str, typ: str, name: str, doc: MdDoc, **props) -> Entity:
        ent = Entity(eid, typ, name, doc.path, {"description": doc.description, **props})
        self.kb.entities[eid] = ent
        return ent

    def run(self) -> ParsedKB:
        for path in sorted(self.root.rglob("*.md")):
            doc = parse_markdown(path, self.root)
            self.kb.docs[doc.path] = doc
        by_dir = lambda d: [doc for p, doc in sorted(self.kb.docs.items()) if p.startswith(d + "/")]
        for doc in by_dir("teams"):
            self.team(doc)
        for doc in by_dir("services"):
            self.service(doc)
        for doc in by_dir("products"):
            self.product(doc)
        for doc in by_dir("projects"):
            self.project(doc)
        for doc in by_dir("customers"):
            self.customer(doc)
        for doc in by_dir("incidents"):
            self.incident(doc)
        for doc in by_dir("runbooks"):
            self.runbook(doc)
        for doc in by_dir("policies"):
            self.policy(doc)
        self.second_pass()
        return self.kb

    # teams ----------------------------------------------------------------
    def team(self, doc: MdDoc) -> None:
        tid, name = title_id_and_name(doc.title)
        rotation = doc.fields.get("primary on-call rotation")
        self.add_entity(tid, "Team", name, doc, manager=doc.fields.get("manager"),
                        technical_lead=doc.fields.get("technical lead"), oncall_rotation=rotation)
        for field_name, role in (("manager", "Manager"), ("technical lead", "Technical Lead")):
            if doc.fields.get(field_name):
                pid = self.kb.add_person(person_name(doc.fields[field_name]), f"{role}, {name}", doc.path)
                self.kb.add_edge(pid, "MEMBER_OF", tid, doc.path, role=role)
        if rotation:
            self.kb.entities[rotation] = Entity(rotation, "OnCallRotation", rotation, doc.path, {"team_id": tid})
            self.kb.add_edge(tid, "HAS_ROTATION", rotation, doc.path)

    # services -------------------------------------------------------------
    def service(self, doc: MdDoc) -> None:
        sid, name = title_id_and_name(doc.title)
        resp = doc.section("Responsibilities")
        rel = doc.section("Reliability notes")
        self.add_entity(sid, "Service", name, doc,
                        responsibilities=resp.bullets if resp else [],
                        reliability_notes=rel.body if rel else "",
                        design_rules=(doc.section("Important design rule").body if doc.section("Important design rule") else ""))
        owner = doc.fields.get("owner")
        if owner:
            for tid in self.idx.ids_in(owner, {"Team"}):
                self.kb.add_edge(tid, "OWNS", sid, doc.path)
        products_field = next((doc.fields[k] for k in ("products", "primary products", "primary product use") if k in doc.fields), "")
        prod_ids = ["PROD-COM", "PROD-BILL", "PROD-SUP"] if "all three" in products_field.lower() else self.idx.ids_in(products_field, {"Product"})
        for pid in prod_ids:
            e = self.kb.add_edge(pid, "BUILT_ON", sid, doc.path)
            e.props.setdefault("listed_in_product_doc", False)
        deps = doc.section("Dependencies")
        if deps:
            self._service_dependencies(sid, deps, doc.path)

    def _service_dependencies(self, sid: str, section: Section, source: str) -> None:
        for item in section.items:
            mentions = self.idx.find(item)
            if not mentions:
                continue
            first = mentions[0].entity_id
            services = [m for m in mentions if type_of(m.entity_id) == "Service"]
            verb = DEP_VERB.search(item)
            if first == sid:
                for m in services:
                    if m.entity_id != sid:
                        self.kb.add_edge(sid, "DEPENDS_ON", m.entity_id, source, note=item)
            elif type_of(first) == "Service" and verb:
                for m in services:
                    if m.start < verb.start() and m.entity_id != sid:
                        self.kb.add_edge(m.entity_id, "DEPENDS_ON", sid, source, note=item)
            elif type_of(first) == "Service":
                for m in services:
                    if m.entity_id != sid:
                        self.kb.add_edge(sid, "DEPENDS_ON", m.entity_id, source, note=item)
            # first mention is a team/project/incident/product: not a service dependency statement

    # products -------------------------------------------------------------
    def product(self, doc: MdDoc) -> None:
        pid, name = title_id_and_name(doc.title)
        self.add_entity(pid, "Product", name, doc)
        core = doc.section("Core services")
        if core:
            for b in core.bullets:
                for sid in self.idx.ids_in(b, {"Service"}):
                    e = self.kb.add_edge(pid, "BUILT_ON", sid, doc.path)
                    e.props["listed_in_product_doc"] = True
            self.kb.entities[pid].props["notes"] = " ".join(sentences(
                "\n".join(ln for ln in core.body.splitlines() if not ln.strip().startswith("- "))))
        full = doc.preamble + "\n" + "\n".join(s.body for s in doc.sections)
        for cid in self.idx.ids_in(full, {"Customer"}):
            self.kb.add_edge(cid, "USES", pid, doc.path)

    # projects -------------------------------------------------------------
    def project(self, doc: MdDoc) -> None:
        pid, name = title_id_and_name(doc.title)
        scope = doc.section("Scope")
        risk = doc.section("Known risk")
        metric = doc.section("Success metric", "Success criteria")
        self.add_entity(pid, "Project", name, doc,
                        status=doc.fields.get("status"),
                        executive_sponsor=doc.fields.get("executive sponsor"),
                        technical_owner=doc.fields.get("technical owner"),
                        scope=scope.bullets if scope else [],
                        known_risk=risk.body if risk else "",
                        success_metric=metric.body if metric else "")
        if doc.fields.get("executive sponsor"):
            person = self.kb.add_person(person_name(doc.fields["executive sponsor"]), f"Executive sponsor, {name}", doc.path)
            self.kb.add_edge(person, "SPONSORS", pid, doc.path)
        if doc.fields.get("technical owner"):
            person = self.kb.add_person(person_name(doc.fields["technical owner"]), f"Technical owner, {name}", doc.path)
            self.kb.add_edge(person, "TECH_OWNER_OF", pid, doc.path)
        for tid in self.idx.ids_in(doc.fields.get("primary team", ""), {"Team"}):
            self.kb.add_edge(pid, "PRIMARY_TEAM", tid, doc.path)
        involved = doc.section("Services involved")
        if involved:
            for item in involved.items:
                for sid in self.idx.ids_in(item, {"Service"}):
                    self.kb.add_edge(pid, "INVOLVES", sid, doc.path)
                for tid in self.idx.ids_in(item, {"Team"}):
                    self.kb.add_edge(tid, "MENTIONED_AS_INVOLVED", pid, doc.path, note=item)
        deps = doc.section("Dependencies", "Dependency")
        if deps:
            for item in deps.items:
                for eid in self.idx.ids_in(item, {"Project", "Service", "Team"}):
                    if eid != pid:
                        self.kb.add_edge(pid, "DEPENDS_ON", eid, doc.path, note=item)

    # customers ------------------------------------------------------------
    def customer(self, doc: MdDoc) -> None:
        cid, name = title_id_and_name(doc.title)
        notes = doc.section("Operational notes")
        self.add_entity(cid, "Customer", name, doc, operational_notes=notes.body if notes else "")
        for sec_name, typ, rel in (("Products", "Product", "USES"), ("Important services", "Service", "RELIES_ON")):
            sec = doc.section(sec_name)
            if sec:
                for eid in self.idx.ids_in(sec.body, {typ}):
                    self.kb.add_edge(cid, rel, eid, doc.path)
        related = doc.section("Related incidents")
        if related:
            for item in related.items:
                for iid in self.idx.ids_in(item, {"Incident"}):
                    self.kb.add_edge(iid, "IMPACTED", cid, doc.path, note=item)

    # incidents ------------------------------------------------------------
    def incident(self, doc: MdDoc) -> None:
        iid, name = title_id_and_name(doc.title)
        get = lambda *n: (doc.section(*n).body if doc.section(*n) else "")
        self.add_entity(iid, "Incident", name, doc,
                        date=doc.fields.get("date"), severity=doc.fields.get("severity"),
                        summary=get("Summary"), impact=get("Impacted customers", "Impact"),
                        root_cause=get("Root cause"), resolution=get("Resolution"), follow_up=get("Follow-up"),
                        incident_commander=doc.fields.get("incident commander"))
        for sid in self.idx.ids_in(doc.fields.get("primary service", ""), {"Service"}):
            self.kb.add_edge(iid, "AFFECTED", sid, doc.path, primary=True)
        for tid in self.idx.ids_in(doc.fields.get("owner team", ""), {"Team"}):
            self.kb.add_edge(iid, "OWNER_TEAM", tid, doc.path)
        if doc.fields.get("incident commander"):
            person = self.kb.add_person(person_name(doc.fields["incident commander"]), f"Incident commander, {iid}", doc.path)
            self.kb.add_edge(iid, "COMMANDED_BY", person, doc.path)
        impact = get("Impacted customers", "Impact")
        for item in sentences(impact):
            for eid in self.idx.ids_in(item, {"Customer", "Product"}):
                self.kb.add_edge(iid, "IMPACTED", eid, doc.path, note=item)
        for proj in self.idx.ids_in(get("Follow-up"), {"Project"}):
            self.kb.add_edge(iid, "FOLLOW_UP_IN", proj, doc.path, note=get("Follow-up"))

    # runbooks / policies --------------------------------------------------
    def runbook(self, doc: MdDoc) -> None:
        rid = "RB-" + Path(doc.path).stem.upper()
        name = doc.title.replace("Runbook — ", "").strip()
        self.add_entity(rid, "Runbook", name, doc, sections=[s.heading for s in doc.sections])
        targets = self.idx.ids_in(name, {"Service"})
        if not targets:
            targets = [sid for word, sid in SHORT_SERVICE_TITLES.items() if re.search(rf"\b{re.escape(word)}\b", name)]
        for sid in targets:
            self.kb.add_edge(rid, "APPLIES_TO", sid, doc.path)

    def policy(self, doc: MdDoc) -> None:
        pid = "POL-" + Path(doc.path).stem.upper()
        name = doc.title.replace("Policy — ", "").strip()
        reqs = doc.section("Requirements")
        self.add_entity(pid, "Policy", name, doc, requirements=reqs.bullets if reqs else [])
        full = "\n".join(s.body for s in doc.sections)
        for sent in sentences(full):
            if "owns this policy" in sent:
                for tid in self.idx.ids_in(sent, {"Team"}):
                    self.kb.add_edge(tid, "OWNS_POLICY", pid, doc.path)

    # cross-doc ------------------------------------------------------------
    def second_pass(self) -> None:
        primary = {e.src: e.dst for e in self.kb.edges if e.rel == "PRIMARY_TEAM"}
        for path, doc in self.kb.docs.items():
            if not path.startswith("teams/"):
                continue
            tid, _ = title_id_and_name(doc.title)
            text = doc.preamble + "\n" + "\n".join(s.body for s in doc.sections)
            for sent in sentences(text):
                for proj in self.idx.ids_in(sent, {"Project"}):
                    if primary.get(proj) != tid:
                        self.kb.add_edge(tid, "MENTIONED_AS_INVOLVED", proj, doc.path, note=sent)


def parse_kb(root: Path) -> ParsedKB:
    return _Parser(Path(root)).run()
