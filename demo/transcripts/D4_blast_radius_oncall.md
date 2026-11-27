# D4 — Graph blast radius + on-call

_Multi-hop graph traversal plus the on-call system._

## User: If Identity Service degrades, which products and customers are hit, and who is on call?

Identity Service is owned by your team, Identity Platform. If it degrades, it could hit **3 products and 4 customers** [tool:graph_blast_radius:Identity Service].

**Products** (all three are built directly on Identity Service) [tool:graph_blast_radius:Identity Service]:
- BillingPro [doc:products/billingpro.md]
- CommerceCloud [doc:products/commercecloud.md]
- SupportHub [doc:products/supporthub.md]

**Customers** (each one lists Identity Service as important to them) [tool:graph_blast_radius:Identity Service]:
- BluePeak Travel [doc:customers/bluepeak-travel.md]
- GreenLeaf Health [doc:customers/greenleaf-health.md]
- Northstar Retail [doc:customers/northstar-retail.md]
- Redwood Outfitters [doc:customers/redwood-outfitters.md]

**Other services that could degrade with it:**
- **Rely on it directly:** Customer Profile, Data Platform, API Gateway, Order and Payment.
- **Rely on it through API Gateway:** Notification and Search. [tool:graph_blast_radius:Identity Service]

This list comes from the dependency map, so it shows what could be affected, not what has actually broken [tool:graph_blast_radius:Identity Service].

**On call now** (rotation IDENTITY-PRIMARY, shift runs until 2026-11-30 09:00 UTC) [tool:teams_get_oncall:IDENTITY-PRIMARY]:
- **Primary:** Daniel Ortiz, daniel.ortiz@nexora.example
- **Secondary:** Priya Nair, priya.nair@nexora.example
- **Pager:** pager://identity-primary

<details><summary>Tool trace</summary>

| # | Tool | Input | Result |
|---|---|---|---|
| 1 | `graph_ownership_chain` | `{"entity_id": "Identity Service"}` | ok |
| 2 | `graph_blast_radius` | `{"service_id": "Identity Service"}` | ok |
| 3 | `teams_get_oncall` | `{"team_id": "TEAM-ID"}` | ok |

</details>

**Verified citations:** `tool:graph_blast_radius:Identity Service`, `doc:products/billingpro.md`, `doc:products/commercecloud.md`, `doc:products/supporthub.md`, `doc:customers/bluepeak-travel.md`, `doc:customers/greenleaf-health.md`, `doc:customers/northstar-retail.md`, `doc:customers/redwood-outfitters.md`, `tool:teams_get_oncall:IDENTITY-PRIMARY`
