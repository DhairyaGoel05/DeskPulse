# DeskPulse user guide

Detailed setup, launch options, model settings and storage notes for v4.3.1. Start with the [README](../README.md) for an overview.

A Windows device-health pilot and service desk in one application. A person does **not** have to open a ticket for the monitor to act. An employee can still ask for help, request a service or speak to IT even when every device metric looks normal.

## Check the release

The [VERSION](../VERSION) file, Windows setup and test launchers, and the employee, IT and fleet pages show **4.3.1**. This patch changes how the help centre checks sensitive text and routes lost devices. The live repair policy, approval checks and one-attempt limit are unchanged. See [the code change](intake-v4.3.1.diff) and [test output](Test-results-v4.3.1.txt).

## Set up on Windows first

1. Use an ordinary Windows 11 account, **64-bit Python 3.12**, Windows PowerShell 5.1 and current Edge or Chrome. Extract the whole ZIP into a short, writable folder outside a synced drive. Use a fresh folder. For an upgrade from v4.1, v4.2 or v4.3, stop the endpoint and hub and back up both data stores first. Version 4.3.1 keeps the v4.1 data paths and action history. Close any other endpoint using port 8765 before starting.
2. Right-click the folder containing **run.py** and choose **Open in Terminal**. In PowerShell run the following commands. Setup creates a private .venv and installs packages from your configured Python index. It requires network access for uncached packages. No API key or administrator account is required.
    
~~~powershell
.\Setup.cmd
.\Run_Tests.cmd
.\Start_Demo.cmd
~~~

3. Run_Tests.cmd runs 348 tests, then 22 synthetic scenarios and a local replay. Press a key at the end to return to the terminal. Start_Demo.cmd opens two tabs. Use the **IT support queue** and **Employee help center** in those tabs. If the tabs do not open, use the two private links printed in this terminal. The IT tab links to **Endpoint console**. Keep the terminal open. Private links contain access keys. Never share the terminal, share a key, expose this server on a network or copy your app database into a submission.
4. This walkthrough uses isolated synthetic data. Stop with **Ctrl+C** in the terminal. To monitor your real Windows machine next, run the following command.

~~~powershell
.\Start_DeskPulse.cmd
~~~

The regular app runs a **read-only device scan about once a minute** while open, including when both browser tabs are closed. It creates support referrals locally without asking an employee. The IT and employee tabs simulate two roles on one trusted profile. Normal support records persist across restarts. A healthy device might create zero tickets. Local test scenarios stay separate. Machine changes and external services require separate grants.

## Verify v4.3.1 in a few minutes

After setup, run this in PowerShell for just the 22 new checks. No API key is needed.

~~~powershell
Get-Content .\VERSION
.\.venv\Scripts\python.exe -m pytest -q tests\test_help_regressions.py
~~~

Use only synthetic examples in the demo. Open the employee page and select **Ask assistant**. To verify a destination use **Review ticket** and **Submit ticket**, then return home for the next example.

| Example | Expected result |
|---|---|
| Login using Teams is slow | The employee can submit it to Identity services. |
| My phone is lost | Security operations receives a P2 case. |
| My phone lost Wi-Fi during a meeting | The connectivity problem does not trigger a lost-device alert. |
| Tried Welcome123 as password | The form rejects this synthetic example. Never enter a real credential. |

The new checks include advice, direct tickets, replies and consent to forward. The 326 original tests are unchanged. [Validation notes](Validation.md) explain the five separate browser checks, the optional database tests, and what still needs a Windows VM. The [lab procedure](Windows-check.md) is for authorised testing only. Standard launchers leave live repairs off.

## What changed in 4.3

- If a Windows Search decision gets lost on the way back, the hub can deliver the same vote again. The original expiry and local single-attempt limit stay in force. An explicit device receipt ends delivery.
- A quiet ticket now uses the same 15-minute heartbeat as a healthy PC. IT can request closure between heartbeats. The PC sends fresh evidence before it closes a ticket.
- The help center accepts password-expiry and sign-in problems, catches more credential disclosures and separates ordinary meeting and VPN links from security incidents.
- Service labels with repeated Windows suffixes are normalized consistently. An unusable display name is discarded while event counts remain available.
- Optional AI mode defaults to **gpt-6-luna**. The new comparison tool runs the same 22 synthetic scenarios with local rules and the selected model.

## Check the fleet changes

Run **Start_Fleet_Demo.cmd** after setup. This isolated demo works without a key or administrator rights.

1. Choose **View group** on the Editor.exe row to inspect the two devices. Return to **All incidents**, choose **Acknowledge all** and confirm. Each affected PC gets a history record. Acknowledgement grants no permission to repair a PC.
2. Review the quiet service ticket for LAB-0002. Choose **Close ticket** and confirm. Check its history under **All devices** for the request and the simulated PC's receipt.
3. Make a separate decision under **Windows Search reviews**. The demo records it without starting any service. See [the fleet guide](Fleet.md) for a live, enrolled Windows VM.

## Operating boundaries

- CPU or RAM pressure at 90% needs ten consecutive readings on the same metric. The workload model also requires at least ten minutes of sustained change. A backward clock correction resets future readings. See [detection rules](Architecture.md).
- Two clean samples can pause deadlines on measurable conditions. A disk error, crash, service termination or unexpected reboot keeps its support deadline when the log window ends. IT still has to investigate. A recurrence reuses the existing open reference.
- Employee intake distinguishes sign-in symptoms from credentials, filters common password disclosures, one-time codes, payment cards and personal ID patterns and routes malware to Security operations. Filtered app, service and disk identifiers may appear in escalation evidence. Review identifiers before sharing.
- After 24 hours without a fresh event, a quiet crash or service incident with two clear readings leaves the active queue and stops blocking repairs. Its support deadline continues. An open disk error still blocks repairs.
- The [fleet dashboard](Fleet.md) groups crashes by application, counts distinct device cases, and separates quiet-ticket closure, acknowledgement and one-time Windows Search approval. A fresh, complete report can restore a pending review after a disconnect without extending it or replaying a decision. The standard launchers grant no live repairs.

## Choose the right launcher

| File | What it does |
|---|---|
| Setup.cmd | Creates .venv, installs dependencies and runs pip check. |
| Start_Demo.cmd | Temporary, synthetic two-role walkthrough. No live reads, external model, contacts, forwarding or device changes. A new session starts fresh. |
| Start_DeskPulse.cmd | Normal local pilot. Starts the Windows monitor and both tabs, plus six first-run lab examples confined to the endpoint console. |
| Compare_AI.cmd | Run the synthetic rules and live-model comparison. Requires an approved API key and incurs usage charges. |
| Start_AI.cmd | Starts the local monitor with the optional OpenAI integration. Read the model settings below first. |
| Start_Employee.cmd | Windows tray icon and help center only. Read-only monitor runs in the same process. Only the employee link is shown. |
| Start_Background.cmd | Same tray launcher without browser tabs. Leave the process running. Open support from the icon. |
| Run_Tests.cmd | Pytest, 22 scenario regressions and the 60,000-device synthetic replay. |
| Start_Fleet_Demo.cmd | Twelve synthetic enrollments, separate server and dashboard at port 8866. |
| Start_Fleet_Server.cmd | Persistent fleet service. See docs/Fleet.md to enroll a Windows PC. |
| Windows_Evidence.cmd | Five native read-only observations about one minute apart. Writes printable HTML and JSON under evidence. |

Use one endpoint launcher at a time. A separate fleet server can run alongside one endpoint. The endpoint uses 127.0.0.1 port 8765. The fleet server defaults to 127.0.0.1 port 8866. Use **Stop DeskPulse** from the tray or Ctrl+C before switching. The employee launcher uses the same persistent profile as the normal pilot. Stop the employee launcher, start the normal pilot and review the saved queue as IT. A remote technician cannot sign into the employee launcher. For the live two-role demonstration, stay with Start_DeskPulse.cmd. Closing the process ends collection and notifications. Nothing installs a system service or modifies startup settings.

See the [system diagram](DeskPulse-Architecture.png), [architecture](Architecture.md), [support operations](Operations.md) and [validation report](Validation.md).

## Test your actual machine

~~~powershell
.\Run_Tests.cmd
.\Windows_Evidence.cmd
~~~

The evidence command uses real Windows metrics and selected event counts. It parses the fixed PowerShell scripts, runs an isolated graph with all action grants off, and checks for zero action reservations. Open the latest Windows-*.html and its companion JSON in the evidence folder. Inspect syntax flags and gaps before quoting a result. The short capture cannot establish a one-hour baseline. For the models, keep normal monitoring on for roughly 65 minutes and compare readings in Endpoint console → Windows PC with Task Manager, File Explorer, Services and Event Viewer. Use the synthetic lab to induce failures. Never stop a corporate service, fill your disk or lower device protections for this test.

Reports may include filtered application, service or volume identifiers. They omit raw event messages, the user name, the machine name and file paths. They can still contain build and performance data. Review before sharing. Never distribute .venv, credentials, the database, identifiable screenshots or real support conversations.

## Troubleshooting

- If Python is missing, confirm that *py -3.12 -V* shows Python 3.12. If the launcher is missing, Setup.cmd also tests the *python* command. Use the x64 edition and a short installation path.
- If installation fails, verify your package index and network policy, then rerun Setup.cmd. Use a fresh extraction for an incorrect or incomplete .venv.
- If another copy is running, stop it first. For a port conflict or a demo without native collection, use the commands below separately. Do not share URLs. Session keys change at restart.
- If fields are missing, open Windows PC and inspect coverage. Run the doctor command. Report any blocked PowerShell or event access through the normal IT channel. Incomplete telemetry never qualifies as a healthy result.
- If a support case says **Local only**, no remote IT system has received it. A local reminder or deadline alert cannot wake a real on-call technician. Use official support channels for urgent issues or an unusable computer.

~~~powershell
.\.venv\Scripts\python.exe run.py --port 8877
.\.venv\Scripts\python.exe run.py --manual --no-examples
.\.venv\Scripts\python.exe run.py doctor
~~~


## What actually runs

| Component | Implementation |
|---|---|
| Supervisor | LangGraph conditional routing to capacity, reliability or integrity |
| Diagnosis | Mandatory evidence plus a bounded optional read via an actual in-process MCP ClientSession |
| Knowledge and plan | Local BM25 search across ten reviewed articles, exact family check and typed recommendation |
| Policy | Independent Python checks and a persistent global freeze |
| Human review | LangGraph interrupt, SQLite checkpoint, incident-bound nonce and five-minute expiry |
| Effects | Fixed action adapter, transactional reservation, 24-hour per-device capability limit |
| Verification | Two independent observations. Escalation on partial or uncertain recovery |
| Handoff | Local test desk for fixtures, local live outbox and optional authenticated HTTPS gateway |
| Analyst assistant | Case-specific Q&A, runbook citations, constrained topics, feedback and JSON export |
| Platform | FastAPI, loopback UI, append-style application audit, SQLite and a foreground monitoring thread |
| Employee help | A separate LangGraph flow with bounded classification, 11 local help articles and one optional clarifying question |
| Service desk | Persistent local incidents, reviewed service requests, callbacks, impact, ownership, private notes, SLA escalation, employee feedback |

### Model modes

**Default local mode** uses real statistical detection, retrieval and rule-based specialist decisions. No LLM runs in this mode. It is designed for reproducibility with no credentials. LangGraph, MCP and actual SQLite operations remain active.

**Optional OpenAI mode** uses the Responses API with strict Pydantic outputs for an investigation agent and a planning agent. The first chooses an additional evidence tool and a hypothesis. The second evaluates the findings against the retrieved article. The planner can request one additional unobserved evidence tool, then re-evaluate once. It may explicitly choose human review and an evidence-backed investigation step. Repairs still require the correct citation and capability. The policy engine separately checks every eligibility condition. Invalid output, a failed model call or a timeout blocks automation. The assistant can classify filtered topic words with the model. It renders answers from local evidence.

### Configure optional OpenAI access

Use an approved API account. In the directory containing run.py, open the private settings file in PowerShell.

~~~powershell
$settings = Join-Path $env:LOCALAPPDATA 'DeskPulse.env'
if (!(Test-Path $settings)) { Copy-Item .\.env.example $settings }
notepad $settings
~~~

Fill in OPENAI_API_KEY and save the file as UTF-8. DESKPULSE_MODEL defaults to gpt-6-luna. Choose an available model supporting structured Responses output. The application reads only these two names in AI mode. Existing process variables take precedence, then %LOCALAPPDATA%\DeskPulse.env, then a .env beside run.py. Never include an actual key in source, logs, recordings, screenshots or archives.

### Compare the rules with your configured model

Run this in PowerShell from the extracted folder after setup and private key configuration. This is an explicit, billable test. It uses a temporary profile, simulated telemetry and simulated approval. It cannot start Windows services or send tickets. A normal successful run uses two model calls for each of 19 incidents. A single optional follow-up can bring the total to 57 calls. Four control scenarios generate no incidents and make no calls.

~~~powershell
.\Compare_AI.cmd
~~~

Open **evidence\AI-comparison.html** for the side-by-side table and **evidence\AI-comparison.json** for the per-incident data. A missing key prevents the model run. Read the terminal result before opening an older file. Exit code 0 means both runs passed, 1 flags a regression and 2 marks unavailable or incomplete model evidence. The script reports call counts, successful-response tokens, latency, proposals, final status, reservations and any extra reviews. It prints error classes only. Use an approved private environment and keep the key outside the ZIP.

**What sufficient means.** The AI needs enough consistent evidence to propose the cited runbook step. It can ask for one more reading or choose IT review. The model does not need to know the final root cause. For Windows Search, it can propose a start when the two qualifying readings, event counts and resource checks agree. A human still has to approve that specific start. A separate software switch permits rebuilding only the app-owned lookup index. See [the decision criteria](Architecture.md) and [evaluation limits](Validation.md).

### Try one case

For an initial test without automatic Windows collection, run this command and create a new App crashes case in Endpoint console → Scenario lab.

~~~powershell
.\.venv\Scripts\python.exe run.py --ai --manual --no-examples
~~~

Check Agent decisions, the model token count and the audit trail. An enabled label alone does not confirm a successful model call. Stop with Ctrl+C. To enable automatic Windows collection with the optional model, run the following command.

~~~powershell
.\Start_AI.cmd
~~~

Each model call has a 30-second timeout and an output budget of 2,000 tokens. An unavailable investigation or invalid plan routes to human review. The optional model never receives permission to execute an action.

For employee guidance only ranked category names can be sent for ambiguous matches. Raw descriptions never enter the model. A timeout falls back to local guidance. Final ticket assignment uses local policy. New device investigations can send minimized metrics, event counts, a runbook and diagnostic facts to OpenAI. Use this only with organizational permission. Startup examples always run locally. Run a **new** scenario and inspect the engine label, token usage and audit. The request sets store=false and SDK retries to zero. Provider governance still applies. Repeated requests can incur charges. No external traces are enabled by this launcher.

### Optional effect grants

| Launch option | Effect and boundary |
|---|---|
| `--fleet` | Enable outbound health reporting for a provisioned endpoint. See docs/Fleet.md. |
| --fleet-approvals | Requires --fleet and --enable-search. Routes a pending WSearch decision to central IT for up to 15 minutes with fresh evidence. |
| No flags | Lab repairs can run in private fixtures. Live Windows is read-only. Live escalations appear in the persistent local queue. |
| `--enable-index` | Allows creation of an app-owned lookup database and its missing derived index on live scans. It uses two known keys as probes. First use can create the local reference table. No Windows Search index changes. |
| `--enable-search` | For up to 30 minutes after launch, allow a newly confirmed incident to request one operator-approved WSearch start. The user's existing Windows rights still apply. |
| `--send-tickets` | Dispatch pending **live** events to the configured organization-owned gateway, including prior queued events. Never routes lab cases to the real gateway. |
| `--send-requests` | Enables optional per-ticket consent and delivery of previously queued, consented employee requests. No later messages or private notes are forwarded. |

No flag grants administrator rights. Avoid elevation. Policy rejects missing inputs, a competing incident, unsuitable startup type, boot grace, stale or expired evidence, storage warnings, insufficient headroom or previous attempts in the cooldown. A previous review case is not automatically retried when a flag is later added. Freezing blocks new effects and cannot undo an operation already in progress. Only a matching decision for an already pending case can return from the hub.

## Integrations and storage

See [the gateway contract and operations guide](Operations.md) for the outbound envelope and support ownership. To connect a development MCP inspector to a synthetic snapshot, use `.venv\Scripts\python.exe run.py mcp-demo` as its stdio command. The main app uses the same eight tool definitions in memory. No network MCP listener exists.

The demo launcher uses a separate temporary folder. The live database, test desk, checkpoints and lab fixtures are under `%LOCALAPPDATA%\DeskPulseHybrid-v4.1` or `~/DeskPulseHybrid-v4.1`. Accepted samples are pruned to two hours. Incident evidence snapshots, the case journal, checkpoints, fixtures and delivery metadata persist. They are not tamper-proof. Regulatory retention and endpoint hardening belong in the production deployment. Do not erase pending cases to clear a cooldown. To uninstall, stop the pilot, handle pending cases and remove the extracted directory and application data under your approved retention procedure. No Windows service, startup task or registry entry is installed.

### Existing local data

For an upgrade from v4.1, v4.2 or v4.3, extract the new code separately. Stop both processes and back up the entire %LOCALAPPDATA%\DeskPulseHybrid-v4.1 and %LOCALAPPDATA%\DeskPulseHub-v4.1 folders, or back up the hub's configured PostgreSQL database. The first launch updates the schema in place so open requests, deadlines and recorded attempts persist. Start the new hub first, then the new endpoint. Use matching versions. Avoid running old binaries on upgraded data. For rollback, restore the stopped backups and matching software together.

For a disposable migration trial use an isolated Windows profile and copies. Leave delivery and action flags off. Run the endpoint with --manual --no-examples and review ticket IDs, deadlines and attempt history.

## Source map

| Path | Start here for |
|---|---|
| `fleet.py`, `pulse/hub.py`, `pulse/fleet_policy.py`, `pulse/uplink.py` | Fleet service, database, device publisher and enrollment |
| `pulse/groups.py`, `pulse/ticket_sync.py`, `pulse/notices.py` | Crash group membership, acknowledgement history and scoped ticket closure |
| `fleet_validation.py` | Isolated HTTP and database validation |
| `run.py`, `pulse/report.py` | Startup, single-writer lock, private URL and printable Windows evidence |
| `pulse/windows.py` | Native counters, fixed PowerShell probes, Search start and query |
| `pulse/telemetry.py`, `pulse/detection.py` | Synthetic windows, native collection, anomaly scoring, OLS and gates |
| `pulse/catalog.py`, `pulse/toolbox.py` | Approved KB and MCP server / client |
| `pulse/reasoning.py` | Structured model contracts, local reasoning and case assistant |
| `pulse/workflow.py` | Graph, approvals, effects, reconciliation and case lifecycle |
| `pulse/store.py`, `pulse/delivery.py` | Reservation, outbox, mock desk and HTTPS acknowledgements |
| `pulse/web.py`, `ui/` | Local API and console |
| `evaluate.py`, `compare_ai.py`, `fleet_replay.py`, `tests/` | Regression measurements, replay, safety and API tests |
| `pulse/intake.py`, `pulse/portal.py` | Employee article routing, input checks, support endpoints, deadline and delivery workers |
| `pulse/support.py`, `pulse/tray.py` | SLA policy, monitoring handoff, conversation state, service decisions and local notifications |
| `pulse/showcase.py`, `tests/browser_smoke.py` | Demonstration data and two-session browser checks |

The local console assumes one trusted operator on one profile. The architecture guide separates these implemented features from proposed production identity, durability, retention, clustering and capacity controls.
