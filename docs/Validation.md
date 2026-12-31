# DeskPulse Hybrid v4.3.1 validation

## What ran on this patch

The [test transcript](Test-results-v4.3.1.txt) records a clean extraction on Linux with Python 3.12.16. These tests use local fixtures, isolated Chromium sessions and simulated Windows operations. They neither start a Windows service nor contact a paid model or a live support desk.

| Check | Result | Scope |
|---|---|---|
| Full Python suite | 348 passed | The same 326 test cases collected from v4.3 plus [22 help centre tests](../tests/test_help_regressions.py). All original test files are byte-for-byte unchanged. |
| Focused intake tests | 22 passed | Three Teams sign-in variants, eight credential cases, seven lost-device cases and four unrelated connectivity or audio cases. Included in the 348. |
| Browser walkthroughs | 5 passed | [Employee and IT, with and without showcase mode](../tests/browser_smoke.py), [fleet review](../tests/browser_fleet.py), [fleet actions](../tests/browser_actions.py) and [employee intake](../tests/browser_intake.py). These run separately from pytest. |
| Fleet tests on PostgreSQL | 56 passed | A subset of the 348 repeated with a disposable local PostgreSQL database. No additional tests in the total. |
| Local rules | 22 of 22 | [Scenario output](Scenario-evaluation.json) shows four no-alert controls and zero unexpected reservations. The synthetic scenarios are different from the 22 intake tests. |
| In-memory replay | 60,000 accepted | 60,720 envelopes, 600 duplicates and 120 stale messages. It produced 61 proposed tickets. This did not test HTTP throughput. |

The only change to application logic is in [pulse/intake.py](../pulse/intake.py). See the [source diff](intake-v4.3.1.diff). In this run the original API already accepted the slow Teams sign-in message. The new tests protect that result, including a case where the next sentence contains a credential. The other two behaviours changed. A lost phone now routes to Security operations and a value placed before “as password” is refused.

## What ran on v4.3

On a Windows 11 VM the original build passed 326 checks, 22 simulated scenarios and five native samples. A local IT approval preceded a live Windows Search start. See [the recorded timeline and retest procedure](Windows-check.md). The Windows VM, live model and HTTP batch results below are earlier measurements. They are not v4.3.1 retests.

[Local HTTP log](v4.3/Fleet-validation.json) records one machine running one HTTP server process and a local PostgreSQL database. Sixteen senders sent the reports at the same time. Each synthetic identity sent one report. Setup and enrolment were excluded. The server accepted 60,000 reports in 243.84 seconds, averaging 246.06 reports per second with an 85.4 ms 95th percentile. There was no real network load. Of 660 cases, 600 crash cases appeared in one group alongside 60 urgent cases. Group acknowledgement wrote 600 individual history entries. See [how to run a separate server test](Fleet.md).

[Live-model comparison](v4.3/AI-comparison.html) records all 22 expected outcomes in each mode. The model completed 40 calls using 30,621 tokens. Four scenarios made no calls. In unsafe, multiple and stale, rules proposed starting Search and policy blocked the action. The model proposed review directly on the Search finding. No attempt was reserved in those three scenarios. The lab simulated approvals.

The offline tests use three controlled model behaviors across the same 22 scenarios. A test double following the approved runbook exercises the success path. Another consistently requests review for Search. The comparison identifies the three missed simulated Search attempts, including two cases where the expected final status was already review. An unavailable provider leaves the 18 scenarios with incidents incomplete. None of these test doubles measures a real model.

To collect the live comparison, follow the private configuration instructions in the [user guide](User-guide.md), then run **Compare_AI.cmd**. This uses billable structured Responses requests. The paired evaluation runs in separate temporary profiles. The same synthetic telemetry, graph, tools, policies and expected results apply to each. All approvals are simulated only for LAB cases. Real actions and external ticket delivery stay disabled.

Read **evidence/AI-comparison.html** for a case table and **evidence/AI-comparison.json** for underlying decisions, counts and timing. Examine the missed attempts and extra reviews individually. If a case lacks valid model output, check the classified provider errors before evaluating caution. Four controls are expected to make no model calls. Token totals cover successful responses and exclude missing usage data.

## Reproduce locally

Use Setup.cmd then Run_Tests.cmd. Individual equivalents in an activated Python 3.12 environment follow.

~~~powershell
python -m pip check
python -m pytest -q
python evaluate.py
python fleet_replay.py --devices 60000
~~~

The regression writes evidence/Scenario-evaluation.json. The JSON in docs captures the v4.3.1 local synthetic run. Local timings can vary. The replay does not exercise a live network, broker, database cluster, external queue, LLM, installer or a real endpoint fleet.

Optional developer browser checks need Playwright and its Chromium build in your test environment. They are separate from the default tests. Screenshots of synthetic data go under evidence/screens. If the browser runtime is managed, use an approved equivalent rather than changing corporate restrictions.

~~~powershell
.\.venv\Scripts\python.exe -m pip install playwright
.\.venv\Scripts\python.exe -m playwright install chromium
.\.venv\Scripts\python.exe tests\browser_fleet.py
.\.venv\Scripts\python.exe tests\browser_actions.py
.\.venv\Scripts\python.exe tests\browser_smoke.py --showcase
.\.venv\Scripts\python.exe tests\browser_smoke.py
.\.venv\Scripts\python.exe tests\browser_intake.py
~~~

To repeat the 56 PostgreSQL tests, install requirements-fleet.txt and set TEST_DATABASE_URL to a disposable PostgreSQL database on 127.0.0.1 as described in [Fleet.md](Fleet.md). Keep the connection string private.

~~~powershell
python -m pytest -q tests/test_central_review.py tests/test_fleet_fixes.py tests/test_fleet_concurrency.py tests/test_reliable_delivery.py
~~~

## Release regression cases

| Area | Verified behavior |
|---|---|
| Reply loss | The server retains an offered vote until receipt or expiry within the same active review. A retry can collect the same approval or rejection. A lost receipt is retried after restart without repeating the service start. |
| Quiet-ticket traffic | Four reports in a simulated hour at minutes 0, 15, 30 and 45. At minute 7 IT can request closure. Only a fresh report may carry it. A newer gap, recurrence or old duplicate cannot close the ticket. |
| Service labels | Repeated Windows suffixes normalize consistently. Invalid labels are dropped while valid counts remain usable. Invalid numeric telemetry is still rejected. |
| Employee messages | All 11 supplied login and routing examples pass through the corresponding positive and negative API tests. Additional tests cover Unicode IDs, credential context and security routing. |
| Quiet incidents | Recent crash and service tickets block Search. After 24 hours of quiet they leave the active queue while the IT deadline continues. Disk errors remain blockers. A fresh crash can still cancel the final preflight. |
| Ticket closure | Central IT can close a quiet local monitoring ticket with a matching revision. A changed episode or new event prevents closure. Request and receipt are visible even for a newly enrolled device. |
| Short outages | A three-minute network gap hides an undecided request until matching fresh evidence returns. The expiry stays fixed. The regression also checks stale v4.1 state, rejection, replay and duplicate delivery. |
| Concurrent actions | Eight callers raced each action on SQLite and PostgreSQL. Only one group acknowledgement, one closure request and one approval succeeded. Duplicate uploads delivered a single decision. |
| Crash membership | A one-hour delay between two batches of 20 Editor.exe reports leaves the current 40 together. A PC reporting two apps appears under both and counts once. The migration preserves acknowledgement. |
| Group action | Changed membership, wrong role and missing confirmation are rejected. Acknowledgement spans pages, skips previously seen cases and writes one event per affected case. |
| Privacy | The support API rejects tested password, card, one-time code and personal identifier patterns before persistence. A normal password failure, an error number or a Windows event ID can still reach IT. Pattern matching cannot identify every disclosure. |

## Remaining Windows acceptance for v4.3.1

1. Extract to a new directory. Run Setup.cmd and Start_Demo.cmd. Confirm the synthetic banner in both tabs. Show the forecast becoming urgent, the missed response target and a failed second lookup. Stop the process.
2. Launch Start_DeskPulse.cmd without flags. Confirm monitoring starts without typing anything and Device health updates within about a minute. Compare free space, RAM, Windows Search and error counts with native tools. Record gaps honestly. A truly healthy PC can produce zero incidents.
3. Open a direct ticket even if all readings look normal. Verify that the employee cannot see an internal note. Reply, review service decisions, confirm and reopen. Stop and restart the normal process to verify persistence. The new process rotates session keys.
4. Stop the normal app. Launch Start_Background.cmd. Use the Windows notification area icon to open support, submit a synthetic local request and stop the process from its menu. Restart the normal app to check the saved queue. Notifications depend on local Windows settings.
5. Run Windows_Evidence.cmd for a native report. Inspect all four script syntax flags, source coverage, observation timestamps, operating system build, case trace, zero action claims and zero tickets sent. Compare with Windows tools. If partial, state which observations were unavailable and retain that limitation in the test record.
6. Only with explicit authorization on a disposable Windows test image, validate actual repairs, ITSM test acknowledgements and external model behavior separately. The patch still needs a native Windows retest and a centrally approved live repair.

A CI workflow is included for a future Windows and Linux run. This source package does not include a completed hosted CI run, a signed installer, a managed background service, SSO, real remote staff, a contact directory, a hosted support gateway or an enterprise deployment.

