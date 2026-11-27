# D4 — Graph blast radius + on-call

_Multi-hop graph traversal plus the on-call system._

## User: If Identity Service degrades, which products and customers are hit, and who is on call?

If Identity Service (SVC-ID) degrades, three products and four customers are potentially hit. The graph derives this impact from dependency edges, so it is potential, not observed [tool:graph_blast_radius:SVC-ID].

**Products**
- BillingPro [tool:graph_blast_radius:SVC-ID]
- CommerceCloud [tool:graph_blast_radius:SVC-ID]
- SupportHub [tool:graph_blast_radius:SVC-ID]

**Customers** (each lists Identity Service as important)
- BluePeak Travel
- GreenLeaf Health
- Northstar Retail
- Redwood Outfitters [tool:graph_blast_radius:SVC-ID]

**Dependent services**
- Directly dependent: Customer Profile Service, Data Platform, API Gateway, Order Service and Payment Service.
- Dependent through API Gateway: Notification Service and Search Service. [tool:graph_blast_radius:SVC-ID]

**On call (Identity Platform, IDENTITY-PRIMARY)**
- The current shift runs from 2026-11-23 09:00 UTC to 2026-11-30 09:00 UTC.
- Primary: Daniel Ortiz (daniel.ortiz@nexora.example).
- Secondary: Priya Nair (priya.nair@nexora.example).
- Pager: pager://identity-primary [tool:teams_get_oncall:IDENTITY-PRIMARY]

The runbook is "Identity Service Outage" [doc:runbooks/identity-outage.md].

<details><summary>Tool trace</summary>

| # | Tool | Input | Result |
|---|---|---|---|
| 1 | `teams_list` | `{}` | ok |
| 2 | `services_get` | `{"service_id": "Identity Service"}` | ok |
| 3 | `teams_get_oncall` | `{"team_id": "TEAM-ID"}` | ok |
| 4 | `graph_blast_radius` | `{"service_id": "SVC-ID"}` | ok |

</details>

**Verified citations:** `tool:graph_blast_radius:SVC-ID`, `tool:teams_get_oncall:IDENTITY-PRIMARY`, `doc:runbooks/identity-outage.md`
