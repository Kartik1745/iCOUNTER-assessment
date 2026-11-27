# D3 — Persistent user memory across sessions

_Session A stores a fact about the user; a brand-new session B uses it to resolve 'my team'._

## User (session A): I'm on the Identity Platform team. Please keep answers brief.

Got it. I've saved that you're on the Identity Platform team and that you want brief answers. What do you need help with?

<details><summary>Tool trace</summary>

| # | Tool | Input | Result |
|---|---|---|---|
| 1 | `memory_save` | `{"kind": "profile", "content": "User is on the Identity Platform team.", "evidence_quote": "I'm on the Identity Platform` | ok |
| 2 | `memory_save` | `{"kind": "preference", "content": "User prefers brief answers.", "evidence_quote": "Please keep answers brief."}` | ok |

</details>

**Verified citations:** none

## User (session B, new session): Any open tickets for my team's services, and which incidents caused them?

Your team owns SVC-ID, and it has 4 active tickets. None of them is linked to an incident. Each has `incident_id` null, and all four belong to project PROJ-ORION.

- **TCK-1017** is "Migrate legacy OAuth clients to Identity Service". It is P1 and in progress, assigned to Daniel Ortiz. [tool:tickets_get:TCK-1017]
- **TCK-1021** is "Security approval for high-risk Orion authentication changes". It is P2 and open, assigned to Aisha Patel. It sits with the Security Engineering team (TEAM-SEC), not yours. [tool:tickets_get:TCK-1021]
- **TCK-1018** is "Standardize token validation". It is P2 and open, assigned to Daniel Ortiz. It also covers SVC-GW. [tool:tickets_get:TCK-1018]
- **TCK-1019** is "Retire duplicate authentication libraries". It is P3 and open, assigned to Priya Nair. [tool:tickets_get:TCK-1019]

These come from the search on SVC-ID. [tool:tickets_search:active]

<details><summary>Tool trace</summary>

| # | Tool | Input | Result |
|---|---|---|---|
| 1 | `teams_list` | `{}` | ok |
| 2 | `tickets_search` | `{"service_id": "SVC-ID", "status": "active"}` | ok |

</details>

**Verified citations:** `tool:tickets_get:TCK-1017`, `tool:tickets_get:TCK-1021`, `tool:tickets_get:TCK-1018`, `tool:tickets_get:TCK-1019`, `tool:tickets_search:active`

---
- Stored memories after session A: ['User prefers brief answers.', 'User is on the Identity Platform team.']