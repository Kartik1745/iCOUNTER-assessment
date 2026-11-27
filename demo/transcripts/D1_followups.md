# D1 — Multi-turn follow-ups (PDF example)

_Context-aware follow-ups: 'it' resolves to Project Apollo._

## User: Tell me about Project Apollo.

**Project Apollo** is an in-progress project to modernize how Nexora sends notifications to customers [doc:projects/project-apollo.md].

**Ownership**
- Executive sponsor: Rohan Iyer (EMP-007), Engineering Manager, Customer Experience [doc:projects/project-apollo.md]
- Technical owner: Mei Wong (EMP-008), Technical Lead, Customer Experience [doc:projects/project-apollo.md]
- Primary team: Customer Experience (TEAM-CX) [doc:projects/project-apollo.md]
- The sources disagree on which team runs it. The Payments Engineering team doc lists Apollo among that team's "recent projects" [doc:teams/payments-engineering.md], but the project's own doc names Customer Experience as the primary team [doc:projects/project-apollo.md]. The project doc is the official source, so Payments Engineering is at most involved, not the owner.

**Scope**
- Move old notification workflows onto Notification Service [doc:projects/project-apollo.md]
- Standardize customers' communication preferences through Customer Profile Service [doc:projects/project-apollo.md]
- Make it easier to see whether notifications are delivered [doc:projects/project-apollo.md]

**Dependencies**
- Project Atlas, for its observability standards for new dashboards [doc:projects/project-apollo.md]
- Identity Service (SVC-ID), for authenticated admin workflows [doc:projects/project-apollo.md]
- No other projects depend on Apollo [tool:projects_get_dependencies:PROJ-APOLLO]

**Known risk**
If Customer Profile Service returns out-of-date communication preferences, notifications could go out with the wrong settings. To guard against this, the project needs metrics showing how fresh preferences are before each migration stage [doc:projects/project-apollo.md].

**Success metric:** none is recorded in the KB [tool:projects_get:PROJ-APOLLO].

I can also look up the project's tickets, the teams that own Notification Service and Customer Profile Service, or how those services are running right now.

<details><summary>Tool trace</summary>

| # | Tool | Input | Result |
|---|---|---|---|
| 1 | `projects_get` | `{"project_id": "PROJ-APOLLO"}` | ok |
| 2 | `projects_get_dependencies` | `{"project_id": "PROJ-APOLLO"}` | ok |

</details>

**Verified citations:** `doc:projects/project-apollo.md`, `doc:teams/payments-engineering.md`, `tool:projects_get_dependencies:PROJ-APOLLO`, `tool:projects_get:PROJ-APOLLO`

## User: Who owns it?

Customer Experience (TEAM-CX) owns Project Apollo, and Rohan Iyer and Mei Wong hold the named roles [doc:projects/project-apollo.md].

**Ownership roles**
- **Executive sponsor:** Rohan Iyer (EMP-007), Engineering Manager, Customer Experience [doc:projects/project-apollo.md]
- **Technical owner:** Mei Wong (EMP-008), Technical Lead, Customer Experience [doc:projects/project-apollo.md]
- **Primary team:** Customer Experience (TEAM-CX) [doc:projects/project-apollo.md]

**Conflicting source:** The Payments Engineering team doc lists Apollo among that team's recent projects [doc:teams/payments-engineering.md]. The project's own doc names Customer Experience as the primary team, and that doc is the official source. So Payments Engineering may be involved, but it doesn't own the project [tool:projects_get:PROJ-APOLLO].

**Who owns the services Apollo uses**
- Notification Service (SVC-NOTIFY): Customer Experience [tool:graph_ownership_chain:PROJ-APOLLO]
- Customer Profile Service (SVC-CUST): Customer Experience [tool:graph_ownership_chain:PROJ-APOLLO]
- API Gateway (SVC-GW): TEAM-PLAT, a different team [tool:graph_ownership_chain:PROJ-APOLLO]

<details><summary>Tool trace</summary>

| # | Tool | Input | Result |
|---|---|---|---|
| 1 | `projects_get` | `{"project_id": "PROJ-APOLLO"}` | ok |
| 2 | `graph_ownership_chain` | `{"entity_id": "PROJ-APOLLO"}` | ok |

</details>

**Verified citations:** `doc:projects/project-apollo.md`, `doc:teams/payments-engineering.md`, `tool:projects_get:PROJ-APOLLO`, `tool:graph_ownership_chain:PROJ-APOLLO`

## User: What services does it depend on?

Project Apollo has one formal service dependency, Identity Service (SVC-ID), and it also works directly with three other services [tool:projects_get_services:PROJ-APOLLO].

**Service it depends on**
- **Identity Service (SVC-ID):** owned by Identity Platform (TEAM-ID). Apollo needs it for logged-in admin workflows [doc:projects/project-apollo.md].

**Services the project works on**
- **Notification Service (SVC-NOTIFY):** owned by Customer Experience. Old notification workflows are being moved onto it [doc:projects/project-apollo.md].
- **Customer Profile Service (SVC-CUST):** owned by Customer Experience. It provides the standardized communication preferences [doc:projects/project-apollo.md].
- **API Gateway (SVC-GW):** owned by Core Platform (TEAM-PLAT) [tool:projects_get_services:PROJ-APOLLO].

**Other dependency (a project, not a service)**
- **Project Atlas:** Apollo uses its observability standards for new dashboards [tool:projects_get_dependencies:PROJ-APOLLO].

Of these, only Identity Service and API Gateway are owned by teams outside Customer Experience.

<details><summary>Tool trace</summary>

| # | Tool | Input | Result |
|---|---|---|---|
| 1 | `projects_get_services` | `{"project_id": "PROJ-APOLLO"}` | ok |
| 2 | `projects_get_dependencies` | `{"project_id": "PROJ-APOLLO"}` | ok |

</details>

**Verified citations:** `tool:projects_get_services:PROJ-APOLLO`, `doc:projects/project-apollo.md`, `tool:projects_get_dependencies:PROJ-APOLLO`
