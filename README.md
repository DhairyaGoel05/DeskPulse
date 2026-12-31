# DeskPulse

[![Tests](https://github.com/DhairyaGoel05/DeskPulse/actions/workflows/tests.yml/badge.svg)](https://github.com/DhairyaGoel05/DeskPulse/actions/workflows/tests.yml)
![Python 3.12](https://img.shields.io/badge/python-3.12-blue)
![Version 4.3.1](https://img.shields.io/badge/version-4.3.1-green)

**Author:** Dhairya Goel

DeskPulse finds Windows problems before an employee has to report them. It checks the PC about once a minute, investigates with a small team of agents, and asks IT to approve one safe repair. It then tests that the repair worked. Anything unclear, unsafe or unsuccessful becomes an IT ticket with the evidence attached.

> **Rules detect. Agents investigate. Guardrails decide. A person approves. Code repairs once and checks twice.**

![DeskPulse architecture](docs/DeskPulse-Architecture.png)

## Contents

- [What it does](#what-it-does)
- [Quick start](#quick-start)
- [Five-minute demo](#five-minute-demo)
- [How a case moves](#how-a-case-moves)
- [Safety checks](#safety-checks)
- [Where data is stored](#where-data-is-stored)
- [Test results](#test-results)
- [Scale and cost](#scale-and-cost)
- [Limits](#limits)
- [Project structure](#project-structure)

## What it does

| Problem | When DeskPulse opens a case | What happens |
|---|---|---|
| Windows Search stopped | Stopped in two readings although it should start automatically | IT can approve one start |
| Disk filling up | Forecast to reach 5 GiB within 24 hours, or 10 GiB or less free | IT ticket, raised to P2 at 5 GiB |
| High CPU or memory | 90% or more for ten readings, or unusual for this PC | IT ticket |
| App crashes or service failures | Three or more in 15 minutes | IT ticket |
| Disk errors | One Disk 7 or NTFS 55 event | P2 ticket, repairs blocked |
| Unexpected shutdowns | Two or more in 24 hours | P2 ticket |
| Missing readings | Three incomplete readings in a row | IT ticket |

Employees also have a help page for problems a PC cannot measure, such as a lost phone or a microphone that does not work in a meeting.

## Quick start

You need Windows 11 and **64-bit Python 3.12**. The demo needs no API key and no administrator rights.

```powershell
git clone https://github.com/DhairyaGoel05/DeskPulse.git
cd DeskPulse
.\Setup.cmd
.\Start_Demo.cmd
```

Two browser tabs open: the IT support queue and the employee help center. The demo uses made-up data and changes nothing in Windows. Press **Ctrl+C** in the terminal to stop it.

| Command | Use it to |
|---|---|
| `Start_Demo.cmd` | See the full workflow with made-up data |
| `Start_Fleet_Demo.cmd` | Open the central dashboard with 12 simulated PCs |
| `Start_DeskPulse.cmd` | Monitor your own PC in read-only mode |
| `Run_Tests.cmd` | Run all tests, 22 scenarios and the 60,000-device replay |
| `Start_AI.cmd` | Turn on the optional OpenAI model (`gpt-6-luna` by default) |

The terminal prints private links that contain access keys, so do not share it. The [user guide](docs/User-guide.md) covers every launch option, the model settings and troubleshooting.

## Five-minute demo

1. In the **Support queue**, open **Disk space forecast**. The monitor raised this ticket, not an employee.
2. Click **Simulate critical disk space**. The same ticket moves from P3 to P2.
3. Open **Endpoint console**, choose **Search • request approval**, click **Run scenario** and approve it. Read the steps under **Agent decisions**.
4. Run **Search • fail second probe** and approve it. The second check fails, so the case goes to IT and is not retried.
5. Run **Search • low headroom**. The PC is too busy, so the guardrail blocks the repair.

**Agent decisions for an approved repair (demo data)**

<img src="docs/images/agent-decisions.png" alt="Agent decisions from the supervisor to two passed checks and recovery" width="720">

**IT support queue (demo data)**

![IT support queue with four tickets, priorities and deadlines](docs/images/it-queue.png)

**Fleet dashboard (simulated PCs)**

![Fleet dashboard where the same crash on two PCs appears as one row](docs/images/fleet-dashboard.png)

## How a case moves

```mermaid
flowchart TD
    W[Windows PC] --> C[Collector: read-only PowerShell]
    C --> V[Reading check]
    V --> D[Detection: rules, forecast, k-NN]
    D -->|no problem| OK[Keep watching]
    D -->|problem found| S[LangGraph supervisor]
    S --> A1[Capacity agent]
    S --> A2[Reliability agent]
    S --> A3[Integrity agent]
    A1 --> M[[MCP: 8 read-only tools]]
    A2 --> M
    A3 --> M
    M --> P[Planner agent]
    P --> KB[(10 runbooks, BM25 search)]
    P -.optional.-> LLM[OpenAI model: fixed choices only]
    P --> G[Safety policy]
    G -->|start Windows Search| H{{Human approval}}
    G -->|rebuild own index, if permitted| E[Executor: one attempt]
    G -->|blocked| T[IT ticket]
    H -->|approved| E
    H -->|rejected or expired| T
    E --> VF[Verifier: two checks]
    VF -->|passed| R[Recovered]
    VF -->|failed| T
```

The supervisor picks one specialist for each problem. The specialist collects facts, and the planner finds the approved runbook. The model can suggest a step or ask for one more reading. It cannot run a command, change a rule or approve a repair. DeskPulse also works fully without a model.

## Safety checks

| # | Check | What it stops |
|---|---|---|
| 1 | Windows readings | Impossible or missing values, and raw log text |
| 2 | Employee privacy | Likely passwords, codes, card numbers and personal IDs |
| 3 | Model output | Any action outside a short approved list |
| 4 | Permission to act | Repairs on old data, on a busy PC, during another incident or twice in 24 hours |
| 5 | Recovery | Calling a case fixed before two checks pass |
| 6 | Fleet reports | Wrong device keys, old reports, and approvals for another PC or case |

DeskPulse is read-only by default. Starting Windows Search is its only Windows repair, and it needs a launch permission that lasts 30 minutes as well as IT approval for that case.

## Where data is stored

| Store | Where | Contents |
|---|---|---|
| `operations.db` (SQLite) | Each PC | Readings, cases, agent steps, tickets and repair attempts |
| `checkpoints.db` (SQLite) | Each PC | Paused LangGraph cases, so an approval survives a restart |
| `lookup.db` (SQLite) | Each PC | A small index that belongs to DeskPulse |
| PostgreSQL | Central server | Devices, cases, crash groups, approvals and history (the demo uses SQLite) |

## Test results

| Test | Build | Result |
|---|---|---|
| Automated tests on Windows and Linux | v4.3.1 | 348 passed ([latest runs](https://github.com/DhairyaGoel05/DeskPulse/actions)) |
| Simulated device scenarios | v4.3.1 | 22 of 22 matched the expected result |
| Real repair on a Windows 11 VM | v4.3 | Detected in 89 seconds. Recovered 55 seconds after approval ([log](docs/v4.3/Windows-repair-log.txt)) |
| Rules compared with the live model | v4.3 | Both matched 22 of 22 ([data](docs/v4.3/AI-comparison.json)) |
| 60,000 simulated reports to one server | v4.3 | 243.84 seconds, about 246 a second ([data](docs/v4.3/Fleet-validation.json)) |

In an earlier VM trial, Windows restarted Search by itself before the approval. DeskPulse left it alone and sent the case to IT ([log](docs/v4.3/Windows-first-trial-log.txt)). See the [validation report](docs/Validation.md) for what each test covers.

## Scale and cost

- Each PC does its own checks and sends a small report every 15 minutes, or sooner when something changes. For 60,000 quiet PCs that averages 67 reports a second.
- The same app crash on many PCs appears as one row for IT.
- Routine checks use no AI tokens. Cases in the comparison averaged about 1,700 tokens. At 600 AI-assisted cases a day, that is at most about $0.51 a day at $0.10 per million input tokens and $0.50 per million output tokens. Hosting and support are extra.

## Limits

- Only one Windows repair is implemented. Every other problem goes to IT.
- The 60,000 PCs were simulated on one machine with no real network traffic.
- A repair approved from the central dashboard has been tested with simulated PCs only.
- All IT staff share one dashboard key, so the history cannot show who approved a repair. Separate logins must come before a real rollout.
- The password check is cautious and can refuse a harmless message, which the employee then has to reword.

## Project structure

```text
pulse/        Monitoring, detection, agents, guardrails, tickets and fleet server
ui/           Employee, IT and fleet pages
tests/        Automated and browser tests
docs/         Architecture, guides, test results and evidence
run.py        Starts DeskPulse on one PC
fleet.py      Starts the central fleet server
```

| To understand | Read |
|---|---|
| Agent steps, guardrails and approval | [`pulse/workflow.py`](pulse/workflow.py) |
| Detection rules and disk forecast | [`pulse/detection.py`](pulse/detection.py) |
| Model calls and their limits | [`pulse/reasoning.py`](pulse/reasoning.py) |
| Windows readings and the Search start | [`pulse/windows.py`](pulse/windows.py) |
| Central approvals | [`pulse/fleet_policy.py`](pulse/fleet_policy.py) |

**Built with:** Python, LangGraph, Model Context Protocol, FastAPI, Pydantic, SQLite, PostgreSQL, PowerShell and the OpenAI Responses API.

**More documentation:** [User guide](docs/User-guide.md) · [Architecture](docs/Architecture.md) · [Fleet](docs/Fleet.md) · [Support operations](docs/Operations.md) · [Validation](docs/Validation.md) · [Windows test procedure](docs/Windows-check.md)
