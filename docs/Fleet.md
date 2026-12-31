# Central fleet service

The hub is a separate FastAPI process with its own database, enrollment and operator console. Enrolled devices publish outbound snapshots. IT can inspect crash groups, acknowledge open members, request closure of quiet monitoring tickets and decide a pending Windows Search request. Employees' conversations and external ITSM assignments stay separate.

## 1. Walk through the temporary fleet

Run **Setup.cmd** then **Start_Fleet_Demo.cmd**. This uses a temporary SQLite database and an actual HTTP listener on 127.0.0.1 port 8866. Twelve synthetic identities are enrolled. Eleven send an authenticated report over loopback. One device is late and one has never reported. Five device incidents produce four queue entries. Open **View group** for both Editor.exe crashes. Return to **All incidents** and select **Acknowledge all**. Confirm the number of cases. Check each member's history. Select **Close ticket** on the quiet service ticket and confirm. Use **All devices** to inspect LAB-0002. The demonstration client checks for closure every three seconds. Refresh to see the receipt. Under **Windows Search reviews**, approve or reject the synthetic request and confirm the device ID. This records a decision on a test server. The fixture has no Windows executor. Stop with Ctrl+C and keep the private link confidential.

## 2. Connect a real Windows VM to a persistent hub

Use two ordinary PowerShell windows in the same extracted project folder. This local check needs no cloud key, paid service, live repair grant or elevated account. Stop any earlier demo first. The hub and endpoint are separate processes and can run together on ports 8866 and 8765.

**Terminal A** runs the persistent hub. Its dashboard opens in a browser.

~~~powershell
.\Start_Fleet_Server.cmd
~~~

**Terminal B** enrolls this test profile and starts read-only Windows collection. Use a fresh alias for each independent installation. Save the one-time token in your approved secret store if you need to start a later session. The assignment below places the token only in this PowerShell process and its children.

~~~powershell
$env:DESKPULSE_FLEET_URL = "http://127.0.0.1:8866"
$env:DESKPULSE_FLEET_ID = "WIN-VM-01"
$env:DESKPULSE_FLEET_KEY = (& .\.venv\Scripts\python.exe fleet.py enroll $env:DESKPULSE_FLEET_ID)
if ($LASTEXITCODE -ne 0) { throw "Enrollment failed" }
.\.venv\Scripts\python.exe run.py --fleet --no-examples
~~~

The endpoint starts its own two local tabs. In the fleet tab select **All devices** and refresh after a scan. A healthy VM can have no incidents. In the endpoint console open Windows PC for delivery status. Newly enrolled profiles should use a new device ID if the local database was reset. The server rejects reused sequence numbers. Enrollment will never overwrite an existing ID. Reuse the previously saved key for subsequent starts. To decommission or replace the device, stop its process, revoke the old ID and provision a fresh ID and key.

~~~powershell
.\.venv\Scripts\python.exe fleet.py revoke WIN-VM-01
Remove-Item Env:DESKPULSE_FLEET_KEY
~~~

Each accepted endpoint reading evaluates local conditions. A new incident, clearance, priority or coverage change queues a report on that scan. Unchanged state produces a heartbeat every 15 minutes. The central console marks a reporting device late after 31 minutes. A never-seen device stays pending. Plan staggered launches because the first sample is immediate. In the temporary demo, waiting longer than 31 minutes eventually marks all previously reporting devices late.

## 3. Run a PostgreSQL-backed deployment

For a multi-PC pilot, provision a dedicated test PostgreSQL database and an HTTPS certificate for the hub hostname. Keep the database URL, server certificate key and operator key on the server. Install the optional dependencies in the server environment only.

~~~powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-fleet.txt
~~~

Configure **DESKPULSE_DATABASE_URL** and **DESKPULSE_FLEET_ADMIN** through a secret manager in the hub process. Use a least-privilege database role with access to its dedicated schema, authenticated connections and certificate verification for remote databases. Use a random URL-safe operator secret of at least 32 characters. The example below assumes an authorized private interface and provisioned TLS files. Replace the example IP and paths for your test environment.

~~~powershell
.\.venv\Scripts\python.exe fleet.py serve --host 10.10.1.20 --port 8866 --cert C:\certs\hub-chain.pem --key C:\certs\hub-key.pem --no-open
~~~

Non-loopback startup requires PostgreSQL, operator credentials and both TLS files. Use an approved private network, firewall and trusted certificate. Connect a private browser at the matching HTTPS origin with the operator key as a fragment. The browser removes the fragment and uses the key in Authorization headers. Keep URLs and recording windows private. Enroll devices from a trusted provisioning process against the same database. Deliver only their own ID, token and HTTPS origin to each endpoint. No endpoint needs the database or operator credentials. A central API can be scaled to multiple processes sharing PostgreSQL and the operator key. Each current process has up to 16 database connections. Size the pool and database accordingly.

## 4. Behavior and limits

- POST /v1/reports accepts one bounded device snapshot. Fields include a pseudonymous ID, monotonic sequence, observed time, CPU, memory, free GiB, coverage and active alert families with severity, episode ID and sanitized component labels. There are at most ten alerts. Quiet event tickets add their family, episode, reference number, revision and last event time. Up to four such tickets and four closure receipts can travel per report. Extra fields are rejected. No raw events, customer ticket descriptions, contact information, service credentials or AI prompts are submitted.
- A per-device transaction serializes the sequence check and current state update. An identical retry of the latest accepted report returns a duplicate acknowledgement. A different body for the same sequence, stale sequence, older sample, wrong identity or revoked key is rejected. Samples over 24 hours old or more than two minutes ahead are rejected. Partial snapshots cannot clear active incidents.
- The client queues up to 120 snapshots per origin and identity in its local database. Stable devices send a heartbeat every 15 minutes. Changes, open approvals and requested closures trigger delivery on the next scan. An unchanged quiet-ticket offer keeps the normal heartbeat. A sender thread retries with exponential delay up to two minutes. Committed reports leave the buffer on a matching acknowledgement. A malformed local entry or HTTP 400, 409, 413, 415 or 422 records bounded rejection metadata and frees the next sequence. The next scan can enqueue fresh state even when metrics are unchanged. View the endpoint audit trail for skipped reports. Timeouts, authentication failures, throttling and server errors retain the report for retry. Repair invalid enrollment credentials before retries expire. Expiry or overflow can discard old data. This is bounded state synchronization. The local incident journal and ITSM outbox retain separate evidence.
- GET /v1/overview supports a device filter, active/cleared incidents, inventory, late devices, 50-row pages, counts by family and the last 30 transitions for a device. POST /v1/ack requires the operator key and current revision. Acknowledging marks an incident seen. It cannot repair or close it. A complete device snapshot updates the active queue. The end of an event window establishes only that the signal has gone quiet.
- The active queue groups application crashes within 30 minutes of the first event in each group. Matching is case-insensitive. A late report can join a historical group without moving the current window. A device with two crashing applications can appear under both names. Each device case contributes once to the total and has a single revision. Incidents without an application name stay independent. Group membership suggests a possible common cause. Investigate before taking action.
- The operator interface and GET /v1/overview include all application memberships. Internal Python callers of Database.view can request the same view with by_app=True. The earlier single-application projection remains available for compatibility.
- **Acknowledge all** asks IT to confirm the application and number of open cases. POST /v1/groups/ack checks the operator key, confirmation and a snapshot of open device IDs, episodes and revisions across every page. If the reviewed set has changed, refresh and confirm again. The transaction acknowledges the open members and records a separate history entry for each. A case shared across applications is acknowledged once.
- Central SQLite data defaults to %LOCALAPPDATA%\DeskPulseHub-v4.1\fleet.db on Windows. The original endpoint data remains in %LOCALAPPDATA%\DeskPulseHybrid-v4.1. The hub keeps one current snapshot per device and a journal of transitions. Use real per-user identity, managed enrollment and rotation, durable retention policies, backpressure, rate limiting, backups and failover testing before broad deployment. The pilot uses one shared IT role.

### Quiet event tickets

A crash or service termination stops blocking Windows Search after two clear readings and at least 24 hours since the most recent event. An isolated new event resets the wait. Both the scan time and local wall clock must satisfy the interval. Quiet event tickets retain their original IT deadlines. An open disk error or unexpected restart keeps blocking a repair until IT resolves it.

**Close ticket** queues a request for a quiet crash, service, disk or restart ticket owned by the local monitoring desk. Investigate first. POST /v1/tickets/close checks the operator, device, enrollment, episode, ticket, revision and last event. It accepts an otherwise valid, complete snapshot up to one 15-minute heartbeat plus 125 seconds old. Only a later sequence with fresh data can deliver closure.

For a quiet ticket, the publisher requests an optional notification on its existing outbound HTTP response. The first line contains the acknowledgement. The only later message allowed is a fixed refresh marker. A marker triggers a new report, and carries no approval, closure instruction or script. An unchanged PC sends four full reports per hour even when the ticket remains open. A missed marker falls back to the next heartbeat. Expired requests must be reviewed again.

The demonstration hub holds at most one live notification per connected device. It releases the database connection while waiting. A proxy must allow streaming and disable buffering for this path to get prompt notifications. The pilot keeps wake-ups in one process. With multiple workers use shared notification delivery, connection limits, and test the number of open streams under load. The persisted request remains authoritative across worker restarts.

The request expires in 15 minutes. The next qualifying outbound report picks it up. The PC rechecks the local owner, case binding, quiet readings, revision and event time in a write transaction. A new event or local edit can prevent closure. A later report returns the receipt. Look for **Endpoint confirmed closure** in the device history before treating it as complete. The operator can see these ticket actions even for a PC enrolled after the last event. Ordinary --fleet reporting includes this ticket workflow. It grants no permission to change Windows, close employee requests or resolve external service desk records.

## 5. Controlled approval of a Windows Search request

The normal endpoint, the fleet reporting flag alone and the AI launcher grant no Windows repair permission. Test the workflow with the synthetic dashboard first. For a controlled Windows pilot with a previously enrolled device, stop its monitor. Only with IT authorization, in the shell with the enrollment variables, use the following command.

~~~powershell
.\.venv\Scripts\python.exe run.py --fleet --enable-search --fleet-approvals --no-examples
~~~

1. A new eligible WSearch case must already exist on the endpoint. Detection needs two recent readings after boot grace, an automatically configured stopped service, sufficient rights and headroom, complete evidence, a supporting runbook, no competing condition and available action budget. The local grant expires 30 minutes after startup.
2. The endpoint sends an opaque request ID, fixed action, episode ID and expiry with each new qualifying scan. The checkpoint nonce stays local. The central window is at most 15 minutes. Expiry is fixed. A new scan never extends it. A local-only approval remains limited to five minutes.
3. An authenticated operator reviews the device, evidence, remaining time and episode. Acknowledge records ownership separately. A decision at POST /v1/decision is checked against the enrollment, active case, freshness, exact request and expiry. The first decision wins. The endpoint UI can reject a central request locally but cannot approve it.
4. On the next qualifying report the hub offers the decision. The same device, episode, action, request ID and expiry must match. If the response is lost, the same buffered report can retry with a fresh transport identifier. The next fresh scan can also collect the same outstanding vote. Duplicate copies of one HTTP attempt coalesce. A closed, revoked, expired or superseded request cannot be reused. Incomplete or stale readings cannot deliver an action. Only a previously offered vote can retry past the original first-delivery freshness check.
5. After a final live preflight, a permitted operation reserves one attempt before the fixed service call. Two independent status and query checks must pass. Failure or uncertainty goes to local IT review. Subsequent device reports update the hub. An approval alone proves neither execution nor recovery.
6. When the device finishes handling the vote, it records a receipt for POST /v1/review-receipts under its enrollment. The hub verifies every decision field and the prior offer, then records confirmation once. A lost receipt is retried through a local SQLite outbox. A repeat delivery cannot resume a finished checkpoint or reserve a second attempt. A new complete report withdrawing the request also ends the review.

### Lost response and recovery

~~~mermaid
sequenceDiagram
    participant IT as IT operator
    participant H as Fleet hub
    participant P as Endpoint
    IT->>H: Confirm one decision
    P->>H: Send current report
    H--xP: Reply lost after offer
    P->>H: Retry matching report
    H-->>P: Same decision and expiry
    P->>P: Check permission and reserve once
    P->>P: Verify twice or escalate
    P->>H: Confirm decision receipt
    H-->>P: Confirm receipt or accept duplicate
~~~

The endpoint never listens for inbound commands. The receipt confirms handling of the vote. Recovery requires separate verification.

The portal uses one operator key for this pilot. Named user identity, role-based permissions, tamper-resistant operator audit, verified enrollment and device attestation require additional work before organization-wide deployment. The 56 checks in tests/test_central_review.py, tests/test_fleet_fixes.py, tests/test_fleet_concurrency.py and tests/test_reliable_delivery.py run against temporary SQLite by default or the disposable local PostgreSQL database below. They simulate Windows access and service calls.

## 6. Reproduce the measured server path

Run the following in a disposable test environment. These commands target a temporary API process on loopback. They do not post to a deployed fleet. A small smoke test defaults to temporary SQLite. For a large run, first install requirements-fleet.txt, and set TEST_DATABASE_URL to a disposable PostgreSQL instance on 127.0.0.1. The test creates a new randomly named schema with synthetic identities and removes just that schema on completion.

~~~powershell
.\.venv\Scripts\python.exe fleet_validation.py --devices 100
.\.venv\Scripts\python.exe fleet_validation.py --devices 60000 --concurrency 16
~~~

This benchmark sends a real HTTP request for each synthetic identity and checks the server's persisted device and incident totals. The 60,000-device run checks all 600 member IDs across paginated group results, confirms the group acknowledgement and checks for exactly 600 history entries. Enrollment is outside the timed interval. Compare it with **fleet_replay.py**, which tests in-memory correlation, duplicates and late events without any server. Neither workload establishes a guaranteed production capacity.

