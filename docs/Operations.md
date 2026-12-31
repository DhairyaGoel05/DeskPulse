# Operator reference

## How to inspect the workflow

Use the appropriate private URL printed by the launcher. The IT link opens the support queue. The employee link opens the help center. It places the random session token in a fragment, clears the fragment in the UI and sends the token in a header on local API calls. The loopback Host, Origin and JSON content type are checked. Anyone with a link can act as that role. Run only one process per profile. The session is not enterprise identity or segregation of duties. The process is unsuited to network exposure.

Console endpoints are deliberately narrow. See `pulse/web.py` for validated bodies. All state-changing requests require JSON and the console session.

| API path under /api | Purpose |
|---|---|
| GET overview | Current status, lab cases, device samples, controls and recent timeline |
| GET cases/{id} | One incident, approval context, evidence, tools and chat |
| GET cases/{id}/export | Reviewable case JSON, omitting chat and approval nonce |
| POST demo | Run one fixed scenario. No arbitrary telemetry or device selector |
| POST scan, watch | Local native read and foreground scheduling |
| POST cases/{id}/decision | Approve or reject a pending case with its one-time nonce |
| POST cases/{id}/question, feedback | Read-only assistant or analyst label |
| POST fleet | In-memory synthetic event replay |
| POST freeze | Pause or release new effects |

## Monitor ticket lifecycle

Only drive space, load, Windows Search state and monitoring coverage have automatic deadline pauses. Two distinct, complete readings below the clear threshold add a public Condition cleared note and pause both local deadlines. The record stays open for review. A returning condition of the same family and device attaches a new episode to that open ticket. Accumulated active time is preserved and urgency can shorten deadlines. A manual follow-up or explicit escalation can resume them earlier. Human-created incidents have independent clocks. A closed ticket is never silently reused for a different episode.

Disk errors, service terminations, crashes, unexpected shutdowns and other unverified conditions stay on deadline. A quiet signal records the end of observation only. A quiet crash or service event with two clear readings leaves the active fleet queue after 24 hours without new evidence. Its ticket still has a deadline. New events reset the clock even below the threshold for a fresh burst. Open disk and unexpected shutdown cases continue to block a repair. Central IT can explicitly close a quiet, locally owned monitoring ticket after investigation. The endpoint checks it and reports the result on a subsequent scan. See [fleet actions](Fleet.md). The profile migration clears invalid pauses on active event tickets without extending the original targets. It suppresses pending false clearance notices. Already delivered notices need reconciliation in the external desk.

The employee intake path normalizes Unicode and rejects common credential assignments, payment card sequences, one-time codes, employee IDs and recognizable Aadhaar, PAN, SSN and passport formats before creating or updating a ticket. It still accepts ordinary login complaints and diagnostic codes. This heuristic can miss unusual secrets or flag a legitimate number. Keep passwords and identity verification outside the support conversation. Existing saved records require a separate review.

After a lost decision response, leave the current review in place. Check the original deadline and look for the device receipt before interpreting the action history. A confirmed decision receipt means the endpoint handled the decision. Only the local verifier and incident outcome establish recovery. A missing receipt never authorizes a manual repeat.

A quiet ticket can remain on the dashboard between 15-minute heartbeats. IT can queue closure for a recently reporting device. When a PC receives a refresh notification it sends its next complete reading, then checks the ticket reference, episode, local ownership, revision and event time. Never infer completion from a queued request.

The collector schedules scans using a monotonic clock. After wall-clock rollback it removes future measurements, restarts the quiet count, invalidates pending device approvals, clamps affected support targets and retains action claims. A host clock that is still incorrect can distort calendar deadlines. Correct time synchronization at the source.

Device outbox events carry event_type (opened, updated, cleared or returned), a stable incident_key, an episode identifier and a unique event_id. A receiving gateway must apply these events idempotently to the same external issue, order them against the current episode and implement its own pause/resume rules. The cleared envelope retains the original alert snapshot for reference and adds cleared_at. Remote ticket clocks are controlled by that receiver. Schema 2 integrations must accept these additional fields before enabling delivery. Optional service-specific actions still require explicit permission. On WSearch denial, IT gets a specific referral without automatic elevation.

## Device delivery contract

The outbox persists in `operations.db`. The pilot is deliberately offline for live tickets by default. Before enabling delivery, review prior events and obtain authorization for the destination and data. Configure `DESKPULSE_URL` as the exact trusted HTTPS path, without user information, query parameters or fragments. Supply a short-lived `DESKPULSE_TOKEN` through the approved credential mechanism. Launch `run.py --send-tickets` for that session. Never put a production desk key on every endpoint in a fleet. Use a central connector there.

The adapter sends POST JSON with Bearer authorization and `Idempotency-Key` equal to the event ID. It does not follow redirects. A representative shape follows. The exported case contains a concrete example under `outbound`. The gateway accepts only approved live senders.

```json
{
  "schema": 2,
  "mode": "live",
  "incident_key": "DP-EXAMPLE",
  "event_id": "DP-EXAMPLE-P3",
  "reason": "Human review only for this condition",
  "case": {
    "key": "space",
    "title": "Disk space forecast",
    "device": "WIN-EXAMPLE",
    "priority": "P3",
    "opened": 1796119200,
    "team": "Desktop support",
    "evidence": "Estimated eight hours until 5 GiB free.",
    "next_step": "Review capacity and recent changes."
  },
  "observed": {"free": 21.0},
  "runbook": {"id": "KB-202"},
  "audit": []
}
```

The receiver authenticates the device through an identity mapping, checks allowed fields and rejects lab data on the live path. Map `incident_key` to an external correlation ID, the alias to a verified configuration item, `team` to the assignment group, and priority to your impact matrix. Append evidence to internal work notes. Escalations from P3 to P2 must update the same record. A repeated event must return the original ticket. Older events cannot downgrade priority.

Only after a durable ITSM mapping exists, return HTTP 200 or 201 with matching event_id and a ticket_id containing 1 to 80 letters, digits, underscores or hyphens.

```json
{"event_id":"DP-EXAMPLE-P3","ticket_id":"INC0000123"}
```

A lost receipt leaves the same immutable envelope queued. There are at most five attempts, with waits of 60, 120, 240 and 480 seconds in the pilot. The socket timeout is eight seconds. A held event needs operator reconciliation by incident key. An HTTP response does not establish device recovery. The external desk owns closure. LAB receipts belong to the synthetic test desk. Persistent support records exist independently of any external ticket.

## Failures and recovery

- **Expired approval.** Read the trace. A fresh eligible episode needs a fresh decision. Never edit a checkpoint or delete an incident to force a retry.
- **Already claimed.** Preserve the case and inspect the service state. A crash with an uncertain side effect becomes review. There is no automatic re-execution.
- **PowerShell unavailable.** Run `python run.py doctor` inside the virtual environment. Check the published IT policy and permission scope. Missing data stays unknown. Do not bypass execution policies.
- **No live action.** Inspect the current permissions, service startup type, boot grace, observed pair, active cases, stale readings, previous claims, expiry and freeze. Windows may deny the service start. Resolve through IT.
- **Stopped foreground process.** No monitor continues after exit. Restart the normal app to resume monitoring automatically on Windows. Pending approvals resume only while the case and permissions remain valid.
- **No model response.** Verify account/model access with an approved account. A blocked or timed-out recommendation becomes a review. Continue in local mode by restarting without `--ai`.
- **Reporting.** Feedback labels never update the policy or train a model automatically. Review labels before evaluation. The UI displays the most recent 120 cases, with pending cases first.
- **Production gaps.** Add signed deployment and policies, certificate rotation, operator SSO, least-privilege service boundaries, protected audit, freshness leases, change-window checks, cross-tenant tests and reviewable retention before fleet rollout.

## Support center API

The local server maps an opaque session key to an employee profile or the IT role. A client cannot specify another requester or an action on a target machine. Tests issue two distinct employee keys and exercise owner isolation. The launcher uses one local employee and one IT operator. Both tabs belong to the same trusted operator during a demonstration. A person with file access to this Windows profile can read the SQLite database or restart the launcher. Deploy central identity, policy enforcement and encrypted storage before any shared use.

| Route under /api/support | Role | Behavior |
|---|---|---|
| GET home | Both | Returns only visible tickets, allowed actions and availability information. IT sees the whole local queue. |
| POST ask | Employee | Clean a description, retrieve reviewed help and optionally clarify. No writes or side effects. Twelve calls per minute per employee for this feature. |
| POST match | Employee | Up to four open requests in related categories for that profile. No cross-user suggestions. |
| POST tickets | Employee | Create a direct, assistant-originated, catalog or callback request. Returns the ticket reference and duplicate flag. |
| GET tickets/{ref} | Both | Employee receives public history. IT also receives internal notes and the monitor link when present. |
| POST tickets/{ref} | Both | Requires a nonce and the current revision. Server rechecks owner, role, status and action. |
| POST tickets/{ref}/seen | Employee | Monotonic read marker tied to a public sequence number. |

The separate POST /api/showcase/disk route is restricted to IT in a temporary demo. The normal profile rejects this route. No API accepts a custom command or script.

### Create and update examples

Example bodies only. Each operation needs a fresh random 32-character hexadecimal nonce. Reuse that same nonce only to retry the same operation. Never supply a session key in a request body, screenshot or ticket.

~~~json
{
  "nonce": "c2917d7470924ff788378e9891778f3d",
  "description": "Meeting participants cannot hear my microphone",
  "kind": "incident",
  "impact": "blocked",
  "origin": "direct",
  "attach": false,
  "external": false
}
~~~

~~~json
{
  "nonce": "9482447dc05f46ec88a86af21c38812c",
  "revision": 1,
  "action": "wait",
  "text": "Does the microphone input meter move in Windows?"
}
~~~

IT actions include assign, reply, wait, note, escalate, approve, deny and resolve. Only a public IT reply, information request, service decision or proposed resolution counts as first response. Approval alone does not change access, install software or execute a device action. A denial is a proposed resolution. Employees may comment, confirm, rate a closed request once or reopen a resolved/closed case. Reopening resets the response and resolution clocks and any previous service decision. Prior events remain visible. The monitor can raise urgency and reopen its ticket when the same active device condition worsens.

| Priority | Trigger in this pilot | First response | Proposed resolution |
|---|---|---|---|
| P2 | Work blocked, security indication or urgent device finding | 15 min | 2 h |
| P3 | Limited work, ordinary incident or early warning | 4 h | 24 h |
| P4 | Planned service or minor issue | 24 h | 72 h |

These are example elapsed-time targets. A worker checks about every 15 seconds while running, including after restart. Waiting time counts except when a monitored condition has cleared and the timer is paused. A breach moves a case to Service lead and adds one local event per breached stage. No pager integration is enabled. If both targets have passed when a stopped process restarts, the resolution stage takes precedence. A lead escalation changes local ownership. The pilot lacks business calendars and individual on-call assignments.

### Handoff and duplicate policy

- Live monitor referrals are written with the outbox event. The associated device incident is unique. A technician can open its evidence. Quiet readings do not close a support conversation or an ITSM case.
- For employee tickets the unique key uses profile, request type, category and normalized description, plus the preferred window for callbacks. An exact active repeat returns the existing reference. Increased impact can tighten local deadlines. An exact repeat does not attach new data or forward anything. Add a comment for new details. A changed description may be independent and is never silently merged.
- Text is plain, limited to 1,200 characters, escaped for display and filtered for common secrets, payment-card patterns and labelled verification codes. This heuristic can miss sensitive content or reject harmless numbers. Do not enter real credentials, employee data, phone numbers or diagnostic dumps. An optional reading shares only timestamp, processor load, RAM use, free space, Search state and coverage flags from the local profile. A stale reading cannot be attached.
- Use a trusted directory for contact details in production. The pilot identifies the requester as local. The technician can reply in My tickets. A callback request only records a preferred window. A damaged PC or a locked-out user requires an independent channel such as a help number or a second-device portal.
- Configure approved contact links with DESKPULSE_HELP_PHONE, DESKPULSE_HELP_EMAIL and DESKPULSE_HELP_PORTAL before launching. The portal must be a plain HTTPS URL without embedded credentials, query or fragment. The Contact IT page exposes valid contacts and an offline text card. No destination is preconfigured. Links require a user action.

### Optional employee gateway

**--send-requests** enables delivery for explicitly consented new requests and already queued consented events. It uses the same HTTPS settings as the device gateway. This flag is independent of **--send-tickets**. The UI presents a separate checkbox and confirmation before dispatch. Only the initial report and optional selected reading leave the pilot. Comments, internal notes, later priority changes, approvals and status changes stay local. The adapter has no inbound sync.

~~~json
{
  "schema": 3, "mode": "support",
  "incident_key": "INC-EXAMPLE", "event_id": "INC-EXAMPLE-opened",
  "case": {
    "requester_alias": "local", "title": "Microphone or meeting audio",
    "description": "Meeting participants cannot hear my microphone",
    "priority": "P2", "team": "Collaboration support",
    "kind": "incident", "category": "audio", "impact": "blocked", "opened": 1796119200
  },
  "observed": null
}
~~~

The acknowledgement uses the same event_id and ticket_id contract as device events. Verify an authorized requester alias and apply the approved incident, service catalog or callback mapping before persisting a record. Do not treat a local request ID as an external ticket. Review the authorized queue before enabling any real delivery. After five failed attempts, reconcile the event against the receiving desk before deciding whether a retry is safe. The supplied code uses a generic contract. A company-specific ServiceNow, Jira Service Management or other connector, credential vault and authenticated inbound updates require separate deployment.

