# D2 — Hybrid multi-step query (PDF example)

_Combines incident records, the dependency graph, ownership, and runbook retrieval._

## User: The Payment Service had an incident recently. What was affected, who owns the dependency, and what does the relevant runbook recommend?

The most recent Payment Service incident was **INC-1001, Payment Authorization Latency**. It was a Sev-1 on 2026-06-14 [tool:incidents_list:SVC-PAY]. For 47 minutes, the time it took to authorize payments (p95) rose from about 1.2 s to 4.8 s, and checkout conversion dropped for some customers [tool:incidents_get:INC-1001].

## What was affected
**Stated in the KB:**
- **Customers:** Northstar Retail and BluePeak Travel were directly seen in the affected traffic [tool:incidents_get:INC-1001]. Some BluePeak payment attempts showed the higher latency [doc:customers/bluepeak-travel.md].
- **Product:** Other CommerceCloud customers also saw higher latency, but it stayed below their customer-specific alert threshold [doc:incidents/INC-1001-payment-authorization-latency.md].

**Inferred from the dependency graph, not stated in the incident doc:**
- Order Service (SVC-ORD) and Data Platform (SVC-DATA) depend on Payment Service, so they may have been affected too [tool:incidents_get_impact:INC-1001].

## Cause and fix
- **Cause:** A payment processor was degraded. At the same time, a processor-routing configuration made Payment Service call its dependencies more often while waiting for replies, which made the latency worse [tool:incidents_get:INC-1001].
- **Fix:** Payments Engineering reverted the routing configuration and SRE adjusted the circuit-breaker threshold. Latency was back to normal within 12 minutes of the rollback [tool:incidents_get:INC-1001].
- **Follow-up:** Project Mercury was updated to cut those waiting calls and add latency controls for each processor [tool:incidents_get:INC-1001].

## Who owns the dependency
The KB doesn't name an internal service as the failing dependency. The problem was the external processor combined with the routing configuration.
- **Payment Service** and the routing change are owned by **Payments Engineering (TEAM-PAY)** [tool:incidents_get:INC-1001].
- **Incident commander:** Sameer Kulkarni, Technical Lead on SRE [tool:incidents_get:INC-1001].

Payment Service's internal dependencies and their owners [tool:services_get_dependencies:SVC-PAY]:

| Dependency | What it's used for | Owner team |
|---|---|---|
| Identity Service (SVC-ID) | authenticated user context | Identity Platform (TEAM-ID) |
| Order Service (SVC-ORD) | order state | Customer Experience (TEAM-CX) |
| API Gateway (SVC-GW) | incoming traffic | Core Platform (TEAM-PLAT) |
| Data Platform (SVC-DATA) | analytics and operational events | Core Platform (TEAM-PLAT) |

## What the runbook recommends
The runbook is "Payment Service Dependency Failure" [doc:runbooks/payment-database-failure.md#Overview].
1. **First response:**
 - Check the scope on the Payment Service latency and error-rate dashboards.
 - Work out whether the problem is a processor, Identity Service, Order Service or another dependency.
 - Turn on or check circuit breakers before raising timeouts.
 - Avoid retries, which add load to the processor or dependency [doc:runbooks/payment-database-failure.md#Initial response].
2. **Escalation:** For Sev-1, notify Payments Engineering and SRE right away. Bring in Security Engineering if payment-data handling or access controls might be involved [doc:runbooks/payment-database-failure.md#Escalation].
3. **Recovery:** Before restoring normal traffic, check the authorization success rate, p95 latency and downstream queue health [doc:runbooks/payment-database-failure.md#Recovery].
4. **After the incident:** Write a timeline, record how the dependency failed, and log any configuration changes made during mitigation [doc:runbooks/payment-database-failure.md#Post-incident].

The fix used in INC-1001 matches this guidance: the routing change was reverted and the circuit breaker was tuned rather than timeouts or retries being increased.

<details><summary>Tool trace</summary>

| # | Tool | Input | Result |
|---|---|---|---|
| 1 | `incidents_list` | `{"service_id": "SVC-PAY", "limit": 5}` | ok |
| 2 | `incidents_get` | `{"incident_id": "INC-1001"}` | ok |
| 3 | `services_get_dependencies` | `{"service_id": "SVC-PAY"}` | ok |
| 4 | `incidents_get_impact` | `{"incident_id": "INC-1001"}` | ok |
| 5 | `docs_get` | `{"doc_path": "runbooks/payment-database-failure.md"}` | ok |

</details>

**Verified citations:** `tool:incidents_list:SVC-PAY`, `tool:incidents_get:INC-1001`, `doc:customers/bluepeak-travel.md`, `doc:incidents/INC-1001-payment-authorization-latency.md`, `tool:incidents_get_impact:INC-1001`, `tool:services_get_dependencies:SVC-PAY`, `doc:runbooks/payment-database-failure.md#Overview`, `doc:runbooks/payment-database-failure.md#Initial response`, `doc:runbooks/payment-database-failure.md#Escalation`, `doc:runbooks/payment-database-failure.md#Recovery`, `doc:runbooks/payment-database-failure.md#Post-incident`
