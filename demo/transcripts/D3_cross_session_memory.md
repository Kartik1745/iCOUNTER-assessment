# D3 — Persistent user memory across sessions

_Session A stores a fact about the user; a brand-new session B uses it to resolve 'my team'._

## User (session A): I'm on the Identity Platform team. Please keep answers brief.

Got it. I've saved that you're on the Identity Platform team and that you like brief answers. What can I help with?

<details><summary>Tool trace</summary>

| # | Tool | Input | Result |
|---|---|---|---|
| 1 | `memory_save` | `{"kind": "profile", "content": "User is on the Identity Platform team.", "evidence_quote": "I'm on the Identity Platform` | ok |
| 2 | `memory_save` | `{"kind": "preference", "content": "User prefers brief answers.", "evidence_quote": "Please keep answers brief."}` | ok |

</details>

**Verified citations:** none

## User (session B, new session): Any open tickets for my team's services, and which incidents caused them?

Your team has 4 open tickets on its service, the Identity Service (SVC-ID) [tool:teams_get:Identity Platform]. **None of them came from an incident.** All four are Project Orion tasks, with no incident linked [tool:tickets_search:active].

| Ticket | Title | Status / Priority | Assignee |
|---|---|---|---|
| TCK-1017 [tool:tickets_get:TCK-1017] | Migrate legacy OAuth clients to Identity Service | In progress / P1 | Daniel Ortiz |
| TCK-1018 [tool:tickets_get:TCK-1018] | Standardize token validation (also touches SVC-GW) | Open / P2 | Daniel Ortiz |
| TCK-1019 [tool:tickets_get:TCK-1019] | Retire duplicate authentication libraries | Open / P3 | Priya Nair |
| TCK-1021 [tool:tickets_get:TCK-1021] | Security approval for high-risk Orion authentication changes (Security team owns it) | Open / P2 | Aisha Patel |

**Incident follow-ups:** Your team's only incident is INC-1002, Identity Login Degradation (Sev-1, 2026-07-02) [tool:teams_get:Identity Platform]. Both of its follow-up tickets are done:
- TCK-1004 [tool:tickets_get:TCK-1004]
- TCK-1005 [tool:tickets_list_for_incident:INC-1002]

<details><summary>Tool trace</summary>

| # | Tool | Input | Result |
|---|---|---|---|
| 1 | `tickets_search` | `{"team_id": "TEAM-ID", "status": "active"}` | ok |
| 2 | `teams_get` | `{"team_id": "Identity Platform"}` | ok |
| 3 | `tickets_list_for_incident` | `{"incident_id": "INC-1002"}` | ok |
| 4 | `tickets_search` | `{"service_id": "SVC-ID", "status": "active"}` | ok |

</details>

**Verified citations:** `tool:teams_get:Identity Platform`, `tool:tickets_search:active`, `tool:tickets_get:TCK-1017`, `tool:tickets_get:TCK-1018`, `tool:tickets_get:TCK-1019`, `tool:tickets_get:TCK-1021`, `tool:tickets_get:TCK-1004`, `tool:tickets_list_for_incident:INC-1002`

---
- Stored memories after session A: ['User prefers brief answers.', 'User is on the Identity Platform team.']