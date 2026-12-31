# Architecture and engineering decisions

## Operating principle

A device can report capacity pressure before its owner notices. It cannot prove that a person could join a customer meeting, open the correct document or trust a report. The product therefore has two independent paths. Both can reach support. Only the monitoring workflow has a controlled path to the two device capabilities. A normal measurement never rejects an employee report.

## Implemented on one computer

~~~mermaid
flowchart TD
  M["Windows collector"] --> D["Rules and local models"]
  D -->|Finding| S["Supervisor and specialist"]
  D -->|No finding| B["Update local history"]
  S --> R["MCP evidence and runbook"]
  R --> G{"Policy allows action?"}
  G -->|No| T["IT queue"]
  G -->|Low risk| X["Reserve one attempt"]
  G -->|Restricted| A{"Valid IT approval?"}
  A -->|No| T
  A -->|Yes| X
  X --> V{"Two probes pass?"}
  V -->|Yes| K["Record recovery"]
  V -->|No or uncertain| T
  E["Employee"] -->|Optional| H["Read-only guidance"]
  E -->|Direct| I["Report or service request"]
  H -->|Employee submits| I
  I --> T
  T --> C["Reply or propose resolution"]
  C -->|Issue persists| T
  C -->|Employee confirms| F["Close and collect feedback"]
~~~

The local IT and employee portals use loopback. A separate fleet service supports enrolled devices and scoped central review. The normal launcher opens one IT queue and a separate employee page. The IT queue can open Endpoint console. Employee-only tray mode shows the help center on demand. A separate demonstration uses a temporary directory and a dedicated synthetic alias. Real Windows controls, model calls, remote delivery and contact links are disabled there.

### How an incident reaches the fleet dashboard

- The endpoint keeps the most recent event time separately from the time IT opened its ticket. Two clear readings and a full 24 hours since the last crash or service event remove that event as a competing condition. A new event resets the wait. Open disk errors continue to veto a repair. IT deadlines run until resolution.
- A report can carry up to three sanitized application names per crash incident. Each name maps to a time window. Historical windows have separate records. The dashboard joins group memberships to one device case, so acknowledging a shared PC in either group updates both views.
- When IT requests closure, the hub records the device, episode, ticket reference and revision. The endpoint checks ownership and the latest evidence inside the same transaction used to save closure and queue its receipt. Both sides retain a history. Only the Windows Search review mechanism can authorize a start.
- An active approval needs complete recent evidence. Late reports cannot deliver decisions. A fresh matching scan can restore visibility to an undecided request until the original expiry. The hub records an offer separately from the endpoint receipt. A transport retry can return the same decision repeatedly. The durable claim limits the local side effect to one attempt. The endpoint still requires its local grant, live preflight, a durable attempt reservation and two verification probes.

### Collection, uncertainty and proactive detection

| Signal | Evidence window and policy | Result |
|---|---|---|
| CPU and memory | Native counters. Ten consecutive readings at or above 90% on the same metric. Intervals must be 45–125 seconds apart. | Review workload. Preserve active processes. |
| Workload anomaly | Require ten minutes and at least ten consecutive readings. Compare each pair to at least 30 earlier CPU/RAM pairs below 90%. Scale by median absolute deviation with floors of eight and five percentage points. Require all fifth-neighbour distances at least four and CPU at least 70% or memory at least 80% on each reading. | Flag unusual sustained load. A real scheduled workload can look unusual. |
| System volume | Ten GiB or less creates P3. Five GiB or less creates P2. The immediate threshold overrides forecasting. | Review storage. No user files are removed. |
| Disk forecast | Ordinary least squares over 12 five-minute medians covering at least 50 minutes. Reject large gaps, a slope above −0.25 GiB/h and fits below R² 0.85. | Require seven decreasing intervals and no single loss over 40% of total declines. Only forecast with 10 to 25 GiB free. Alert if a continued decline would reach five GiB within 24 hours. At 21 GiB free and −2 GiB/h the estimate is eight hours. |
| Application and service logs | Application Error 1000 or Service Control Manager 7031/7034. Three or more matching records within the respective 15-minute window. | Separate application or service review. Do not sum overlapping windows. |
| Storage and power | Disk 7 or NTFS 55 within 15 minutes. At least two Kernel-Power 41 events in 24 hours. | Urgent investigation. These events alone cannot identify the failed part or cause. |
| Search | WSearch configured automatic and observed stopped twice after ten minutes of uptime. | Check intent, freshness and policy before a possible operator decision. |
| Collection gaps | Incomplete fields or capped sources veto an action. Three consecutive incomplete observations create a coverage referral. | Missing counts are unknown. The optional fleet server tracks late and never-seen devices independently. |

The collector reads fixed counters, matching event counts and up to three validated component labels from EventData. Named executable, service and volume fields are preferred. The collector removes repeated per-user service suffixes until the name stabilizes. Missing or untrusted names are discarded without losing event counts or weakening numeric and coverage checks. Component names can appear in operational tickets and opt-in fleet reports, and are excluded from model input. No screenshot, file contents, process command line, raw event message or employee chat enters the model. Indexed lookups check technical health only. Even a successful Windows Search query cannot prove a specific document can be found.

### What the agents do

The endpoint LangGraph has 11 nodes. Only one specialist runs per finding. The three specialists address capacity, reliability and integrity. They share a typed evidence contract. The planner compares the retrieved runbook with an exact approved article. A separate policy gate controls routes to approval, executor or review. The verifier decides recovery or escalation. A SQLite checkpointer stores a pending approval across restarts. The executor has no arbitrary command input.

| Eight read-only MCP tools | Evidence returned |
|---|---|
| resource_snapshot and event_window | Current CPU, RAM, disk and coverage, plus filtered counts |
| disk_projection and workload_distance | Forecast fit and novelty scores |
| search_configuration and past_outcomes | Service status, startup mode, uptime and recent occurrence count |
| rank_articles and approved_article | BM25-ranked candidates and the approved versioned runbook |

The MCP client and server communicate in process over a fixed incident snapshot. Ten bundled articles drive retrieval. The diagnostic agent can select one extra bounded read. The planner can then request one previously unused tool, re-evaluate once and elect human review with an evidence-backed next step. A repeated request or missing fact ends in review. The authoritative policy decides what may happen even if an optional model proposes otherwise. Action selection is typed. A citation mismatch, missing evidence or failed endpoint model request sends the case to review. In default mode the reasoning uses local rules, measured features and retrieval. No LLM is required.

The employee graph classifies the description, retrieves one of 11 reviewed articles and presents optional clarification. It has no repair or submission tools. Unknown topics go to the service desk. Optional model ranking sees category IDs only and cannot invent a tool. It has limited context, so direct reporting remains available. A service approval records the review. Actual fulfilment belongs to an authorized system. Employees can challenge a resolution or report missing evidence at any time.

### What counts as sufficient evidence

The diagnostic agent chooses one additional read from a closed list. The planner gets the approved article, specialist assessment and typed observations. It also receives five local facts about recency, coverage, competing findings, the two Search readings and the missing index. Those facts contain no identity, credential, service name supplied by a user, nonce or raw event message.

| Candidate | Enough for a recommendation | Authority and checks still required |
|---|---|---|
| Windows Search | The exact KB-101 article, two consecutive safe readings of automatic WSearch stopped after boot grace, complete recent data and no competing finding. Both readings need CPU under 80%, RAM under 85%, over 10 GiB free, fewer than three app crashes and zero service and disk errors. | A person approves this episode after reviewing maintenance intent. Local permission, freeze, freshness, live state and one-attempt policy are rechecked. Two functional probes must pass. |
| App-owned index | KB-102 and evidence that the app's own derived index is missing, with clear resource and event checks. | The local grant permits only the derived index operation. Two lookups must succeed. |
| Other or uncertain findings | A review-only article sends the case to IT. Missing or conflicting evidence allows one targeted read, then review if unresolved. | The model cannot change the article, permission, scope or repair budget. A refusal or an unavailable model leads to review. |

Evidence sufficiency describes the next recommendation. The root cause can still be unknown. Human approval is required for a Search start even if the model is confident.

### Execution contract

- Default startup grants no live device actions. The synthetic lab changes only its own SQLite fixtures.
- With the explicit index grant, only the application's derived lookup index is eligible for creation. Both known lookups must pass. No user file or system index is deleted.
- The Windows Search start grant lasts 30 minutes. The incident also needs two eligible readings, a local decision within five minutes (up to fifteen for central review) and a fresh preflight. The process must hold SERVICE_START access to WSearch when the gate first runs and again before reservation. The service must still be automatic and stopped. Verify Running and a functional query twice, roughly ten seconds apart. Never lower access restrictions if Windows denies a start.
- The policy checks identity, article version, capability, missing fields, competing device findings, CPU, RAM, free storage, storage errors, anomaly evidence, freeze and a 24-hour per-device action budget. The executor records a claim before a side effect. A lost confirmation becomes a review. A freeze blocks new actions but cannot undo an action already started.
- Do not retry an uncertain service action or stop a service as a speculative rollback. Reconcile state with IT. A test failure is deliberately routed to the LAB desk. Live monitoring escalations create a local support record and an outbox event in the same transaction. A local receipt never establishes end-user recovery.

See [Operations.md](Operations.md) for ticket status transitions, support roles, attachments, optional outbound integration and deadlines.

## Proposed production architecture for 60,000 computers

~~~mermaid
flowchart TD
  E["Managed Windows agents"] -->|Device identity| I["Regional ingestion"]
  I --> B["Partitioned event stream"]
  B --> P["Stream processors"]
  P --> H["Metrics and history"]
  P --> C["Incident correlation"]
  C --> G["Diagnosis and policy"]
  G -->|Review| D["Central IT service desk"]
  G -->|Approved capability| J["Signed action queue"]
  J -->|Device polls| W["Local policy and executor"]
  W -->|Receipt and probes| I
  U["Portal, Teams or phone"] --> S["Employee identity and intake"]
  S --> D
  D -->|Public responses| S
  G --> A["Protected audit"]
  D --> A
~~~

This is a target design. The ZIP includes a single-device agent and a separate [multi-device fleet service](Fleet.md) with SQLite or PostgreSQL. The hub groups crashes per executable, records acknowledgement for each open group member, accepts scoped quiet-ticket closure requests and reviews existing Windows Search requests. The managed Azure infrastructure is a proposed deployment. The loopback web service must stay local. Do not open it on a LAN or install 60,000 independent IT consoles.

### Deployment choices

| Layer | Proposed Azure deployment | Why and failure behavior |
|---|---|---|
| Endpoint | Signed, managed Windows agent distributed through Intune. Separate unprivileged collector, narrow local broker and optional user tray. | Observe at 60-second cadence. Keep a bounded encrypted spool, stagger uploads and reject expired work. No arbitrary remote shell. |
| Ingress | Regional HTTPS service with device certificates, tenant binding and enrollment registry. | Validate schema, device identity, sequence, timestamp and size. Rate-limit by tenant. Reject unknown senders. |
| Transport | Event Hubs partitions by tenant and device. Consumer checkpoints, bounded retries and quarantine. | Preserve per-device ordering, deduplicate IDs and replay safe ranges after downtime. Separate urgent events from bulk reporting. |
| Analysis | Stateful stream workers, robust per-device baselines, cohort and release comparison. | Combine site, build, symptom and time. Track missed heartbeats separately from planned suspension or retirement. Avoid alert storms. |
| Data | Azure Data Explorer for metrics, PostgreSQL for workflow and outbox state, protected object storage for retained evidence. | Separate interactive writes from time-series scans. Enforce tenant access, retention, backup/restore drills and deletion policy. |
| Decision and execution | Versioned runbook registry, optional model gateway and independently enforced policies. Service Bus for short-lived approved work. | Check scope again on device. Reject wrong device, replay, changed policy, stale evidence, maintenance conflicts or widespread incidents. Return proof. |
| Employee and IT | Entra ID, authorized employee portal and Teams intake, separate IT and approver roles, authenticated ITSM connector and desk phone. | Use verified contacts from the directory, route lost-device reports independently, sync public replies, preserve private notes, and record each external acknowledgement. |
| Operations | Central secrets management, protected audit, dashboards and on-call alerts. | Track p95 latency, queue age, denial reasons, collector gaps, escalation, model use and blast radius. Freeze by tenant, ring or capability. |

### Capacity assumptions and rollout

A stable device, including a PC with a quiet ticket, sends a heartbeat every 15 minutes with changes queued immediately, about 66.7 steady reports/s for 60,000 PCs under uniform staggering. An endpoint with a pending review or closure request sends its state on each new scan, so the actual rate depends on the open workload. For a heavier design target at 60,000 PCs and one upload per minute, average ingress is 1,000 events per second and 86.4 million per day. At an assumed 2,000 bytes per event before overhead that is 2 MB/s, 172.8 GB/day or 5.184 TB per 30 days. A 5× catch-up test requires 5,000 events/s and 10 MB/s before protocol, indexing and replication. Size actual partitions and storage from measured costs, key distribution, retention and latency. Shorter retention, edge aggregation or five-minute summaries reduce central volume. Keep urgent changes immediate. A one-hour disconnect creates 3.6 million delayed events across the fleet. Apply randomized reconnects and expiry for actions.

At a hypothetical 1% of devices producing one candidate per day, there are 600 candidates before clustering. Up to three optional model calls per candidate would mean at most 1,800 diagnostic/planning calls for those candidates. Employee guidance and analyst chat are separate workloads. These are sizing examples. The model is never called once per raw event.

1. **One computer.** Validate measurements and coverage against native tools. Record no-effect Windows evidence. Test failure paths with synthetic fixtures.
2. **25 then 250 devices.** Use shadow mode across hardware types, sites and shifts. Compare findings to support records and sample apparent negatives. Record collector overhead, P2 misses and false alarms per device-day.
3. **2,500 devices.** Canary an approved low-risk capability only after independent review. Exercise lease expiry, burst ingestion, sleep/wake, revoked identities, gateway downtime, duplicate acknowledgements and rollback of the signed package.
4. **10,000 then 60,000.** Expand only after business owners agree on SLOs, privacy controls and stop conditions. Load-test transport, storage, connectors and multi-region recovery. Halt a ring on unauthorized execution, correlation mistakes, rising incident volume or recovery regressions.

### What to measure

- Detection precision = confirmed actionable alerts divided by reviewed alerts. Recall needs an independently labelled issue set including employee reports and audited negatives. An unmatched manual ticket is a candidate blind spot, not automatically a monitor failure.
- Lead time = first comparable employee report minus first alert on matched incidents. Report the unmatched population separately. Do not invent lead time for prevented incidents.
- Verified recovery rate = attempts passing both probes divided by all attempts. Also measure recurrence over an agreed window, incomplete evidence, time to acknowledge and time to resolution.
- Measure duplicate and false-merge rates, oldest unsent event, response/resolve breaches, reopened tickets, support satisfaction and model cost per investigated case. Separate demo fixtures and real tickets.
- Proposed absolute stop conditions include any unauthorized action or cross-tenant data leak. Keep external dispatch and elevated repairs disabled until independent reviews pass. A replay is evidence about code paths only.

