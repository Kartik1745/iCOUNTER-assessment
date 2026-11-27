# D1 — Multi-turn follow-ups (PDF example)

_Context-aware follow-ups: 'it' resolves to Project Apollo._

## User: Tell me about Project Apollo.

**Project Apollo** is a customer-notification modernization initiative. Its status is **In progress** [doc:projects/project-apollo.md].

**Scope** [doc:projects/project-apollo.md]
- Migrate legacy notification workflows to Notification Service.
- Standardize customer communication preferences through Customer Profile Service.
- Improve observability of notification delivery.

**Ownership** [tool:projects_get:Project Apollo]
- Executive sponsor: Rohan Iyer (Engineering Manager, TEAM-CX)
- Technical owner: Mei Wong (Technical Lead, TEAM-CX)
- Primary team: Customer Experience (TEAM-CX)

**Services involved** [tool:projects_get_services:Project Apollo]
- Customer Profile Service (SVC-CUST), owned by Customer Experience
- Notification Service (SVC-NOTIFY), owned by Customer Experience
- API Gateway (SVC-GW), owned by Core Platform

**Dependencies** [tool:projects_get_dependencies:Project Apollo]
- Project Atlas, for observability standards for new dashboards.
- Identity Service (SVC-ID, owned by Identity Platform), for authenticated administrative workflows.
- No other projects depend on Apollo.

**Known risk**
- If Customer Profile Service returns stale communication preferences, notifications may be sent with outdated settings.
- The project therefore requires preference freshness metrics before each migration stage [tool:projects_get:Project Apollo].

**Gaps and discrepancies**
- No success metric is defined in the KB.
- The Payments Engineering team doc lists Apollo among its recent projects. The project doc names Customer Experience as the primary team, and I treated the project doc as canonical [doc:teams/payments-engineering.md].

<details><summary>Tool trace</summary>

| # | Tool | Input | Result |
|---|---|---|---|
| 1 | `projects_get_services` | `{"project_id": "Project Apollo"}` | ok |
| 2 | `projects_get` | `{"project_id": "Project Apollo"}` | ok |
| 3 | `projects_get_dependencies` | `{"project_id": "Project Apollo"}` | ok |

</details>

**Verified citations:** `doc:projects/project-apollo.md`, `tool:projects_get:Project Apollo`, `tool:projects_get_services:Project Apollo`, `tool:projects_get_dependencies:Project Apollo`, `doc:teams/payments-engineering.md`

## User: Who owns it?

**Project Apollo** is owned by the Customer Experience team (TEAM-CX) [doc:projects/project-apollo.md]. The ownership roles are:

- **Primary team:** Customer Experience (TEAM-CX) [tool:projects_get:Project Apollo]
- **Executive sponsor:** Rohan Iyer (EMP-007), Engineering Manager, TEAM-CX [tool:projects_get:Project Apollo]
- **Technical owner:** Mei Wong (EMP-008), Technical Lead, TEAM-CX [tool:projects_get:Project Apollo]

**Discrepancy:** The Payments Engineering (TEAM-PAY) doc lists Apollo among its recent projects [doc:teams/payments-engineering.md]. The project's own doc names Customer Experience as the primary team, so I treated that as canonical [doc:projects/project-apollo.md].

<details><summary>Tool trace</summary>

| # | Tool | Input | Result |
|---|---|---|---|
| 1 | `projects_get` | `{"project_id": "Project Apollo"}` | ok |

</details>

**Verified citations:** `doc:projects/project-apollo.md`, `tool:projects_get:Project Apollo`, `doc:teams/payments-engineering.md`

## User: What services does it depend on?

Project Apollo has one explicit service dependency:

- **Identity Service (SVC-ID)**, owned by Identity Platform (TEAM-ID). Apollo needs it for authenticated administrative workflows [tool:projects_get_services:Project Apollo] [doc:projects/project-apollo.md].

Apollo also depends on **Project Atlas**, for its observability standards for new dashboards. That is a project dependency, not a service one [tool:projects_get_dependencies:Project Apollo].

Apollo also *involves* three services. The KB lists these as involved, not as dependencies [tool:projects_get_services:Project Apollo]:
- Customer Profile Service (SVC-CUST), owned by Customer Experience
- Notification Service (SVC-NOTIFY), owned by Customer Experience
- API Gateway (SVC-GW), owned by Core Platform

I didn't trace the involved services' own upstream dependencies. I can do that if you want.

<details><summary>Tool trace</summary>

| # | Tool | Input | Result |
|---|---|---|---|
| 1 | `projects_get_services` | `{"project_id": "Project Apollo"}` | ok |
| 2 | `projects_get_dependencies` | `{"project_id": "Project Apollo"}` | ok |

</details>

**Verified citations:** `tool:projects_get_services:Project Apollo`, `doc:projects/project-apollo.md`, `tool:projects_get_dependencies:Project Apollo`
