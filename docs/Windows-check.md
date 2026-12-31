# Recording one Windows Search case

## Original v4.3 Windows 11 VM run

From the test log, 30 December 2026, local time (IST)

| IST | Event |
| --- | --- |
| 13:30:55 | Windows Search stopped for the test |
| 13:32:24 | Problem detected, waiting for approval |
| 13:32:40 | Approval confirmed for one attempt |
| 13:32:56 | Attempt recorded before acting |
| 13:33:03 | Start requested |
| 13:33:19 | Check 1 of 2 passed |
| 13:33:35 | Check 2 of 2 passed, recovered |

Detection took 89 seconds. The approval wait was 16 seconds. Recovery took 55 seconds after approval. The 71 seconds from detection include the approval wait. Total elapsed time was 160 seconds. The console shows UTC, 5 hours 30 minutes behind IST.

This case used local approval and the optional model. In an earlier trial Windows restarted the service itself before approval. DeskPulse left it alone. That case is not evidence of a DeskPulse repair.

## Repeat on a disposable test VM

1. Use only a Windows 11 lab VM you control. Save your work. Confirm that Windows Search is running with automatic startup, that boot completed at least ten minutes ago and that you can restore the service using existing permissions. If Windows policy disables Search, leave it alone. Never interrupt a company machine.
2. If a start was attempted within 24 hours, wait for the cooldown. Preserve the original data and case history. Keep the freeze, competing-incident checks and permission checks in force.
3. Close any other DeskPulse process. Extract the ZIP into a fresh working folder. Follow Setup.cmd and the optional private AI configuration in the user guide. From that folder run the command below. Leave off --ai for a rules-only run. Never include a key in the command or a screenshot.

~~~powershell
.\.venv\Scripts\python.exe run.py --no-examples --enable-search --ai
~~~

4. Confirm that monitoring is active and a normal reading has been captured. The launch grant expires after 30 minutes. On this disposable VM only, open Services, record the local time and stop Windows Search once. Leave its startup type unchanged. If the option is unavailable, stop the test.
5. Wait for two qualifying readings. In the IT queue open Endpoint console, select the Live Windows case and review the evidence. Only approve a single start if Search is still stopped and should be running. If it comes back on its own, record the outcome and leave it running. Do not force a retry or remove a competing ticket.
6. Open Agent decisions. Record the approval, reservation, start request, both checks and outcome. Use Export case JSON to keep a local copy. Review it for device identifiers before sharing. A declined or blocked attempt, uncertainty or a failed check is a valid result to report. It is not a recovery.
7. Confirm the service is back in its original running state. If needed, restore it through the VM’s normal administration process. Record any manual restoration separately. Stop DeskPulse with Ctrl+C.

For a fresh record, convert every timestamp to the same zone. Use the time you stopped the service for detection delay, the operator event for approval and the second successful check for recovery. Keep the two runs separate.
