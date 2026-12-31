"""Exercise the complete app in two isolated sessions using local synthetic data."""

import sys
import tempfile
import subprocess
import os
import socket
from pathlib import Path
from playwright.sync_api import sync_playwright

repo = Path(__file__).resolve().parents[1]
showcase = "--showcase" in sys.argv
dest = Path(os.getenv("SMOKE_REPORTS", str(repo / "evidence" / "screens")))
dest.mkdir(exist_ok=True, parents=True)
testenv = Path(os.getenv("SMOKE_APP_PYTHON", sys.executable)).absolute()


def screenshot(pg, n):
    pg.screenshot(path=dest / (n + ".png"), full_page=True)


def action(pg, a):
    pg.locator('[data-act="' + a + '"]').first.click()


def click(pg, s):
    pg.get_by_role("button", name=s, exact=True).first.click()


def waitText(pg, t):
    pg.get_by_text(t, exact=False).first.wait_for()


def save(pg, mode, body=""):
    pg.locator("#action").select_option(mode)
    if body:
        pg.locator("#reply").fill(body)
    click(pg, "Save update")
    if mode in ("approve", "resolve", "escalate", "deny"):
        click(pg, "Confirm")
    if body:
        waitText(pg, body)


def refresh(pg):
    click(pg, "Refresh")
    pg.wait_for_timeout(450)


def check(pg):
    assert (
        pg.evaluate("document.documentElement.scrollWidth")
        <= pg.viewport_size["width"] + 1
    )


with tempfile.TemporaryDirectory() as temp:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    e = {**os.environ, "LOCALAPPDATA": temp, "TEMP": temp, "TMP": temp, "TMPDIR": temp}
    env = {k: v for k, v in e.items() if not k.startswith(("DESKPULSE_", "OPENAI_"))}
    proc = subprocess.Popen(
        [
            str(testenv),
            "-u",
            "run.py",
            "--port",
            str(port),
            "--no-open",
            ("--showcase" if showcase else "--manual"),
        ],
        cwd=repo,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    try:
        staff, employee = [
            next(line.strip() for line in proc.stdout if line.startswith("http://127."))
            for _ in range(2)
        ]
        with sync_playwright() as pw:
            b = pw.chromium.launch(
                executable_path=os.environ.get("SMOKE_BROWSER"), args=["--disable-gpu"]
            )
            user, agent = [
                b.new_page(viewport={"width": 1380, "height": 900}) for _ in range(2)
            ]
            errors = []
            for pg, url in [(user, employee), (agent, staff)]:
                pg.set_default_timeout(15000)
                pg.on("pageerror", lambda e: errors.append(str(e)))
                pg.goto(url)
                pg.wait_for_selector("nav button")
                assert "#" not in pg.url
            if showcase:
                waitText(agent, "Synthetic walkthrough")
                waitText(agent, "Disk space forecast")
                waitText(agent, "Response overdue")
                screenshot(agent, "demo_queue")
                screenshot(user, "demo_home")
                before = (
                    agent.locator("tr")
                    .filter(has_text="Disk space forecast")
                    .locator("small")
                    .first.inner_text()
                )
                click(agent, "Simulate critical disk space")
                waitText(agent, "Low system drive space")
                after = (
                    agent.locator("tr")
                    .filter(has_text="Low system drive space")
                    .locator("small")
                    .first.inner_text()
                )
                assert (
                    before == after
                    and "P2"
                    in agent.locator("tr")
                    .filter(has_text="Low system drive space")
                    .inner_text()
                )
                click(agent, "Low system drive space")
                waitText(agent, "Priority raised")
                agent.get_by_text("View monitoring evidence", exact=False).click()
                waitText(agent, "Low system drive space")
                waitText(agent, "Synthetic PC")
                screenshot(agent, "demo_monitor")
                agent.get_by_text("IT support queue", exact=False).first.click()
                waitText(agent, "Low system drive space")
                assert not errors, errors
                b.close()
                print(
                    "PASS. Temporary walkthrough, SLA escalation, same-ticket severity increase and linked evidence."
                )
                sys.exit(0)
            screenshot(user, "employee")
            screenshot(agent, "desk0")
            user.locator("#desc").fill("My microphone is not working in Teams")
            click(user, "Ask assistant")
            waitText(user, "Is this limited to one meeting app?")
            click(user, "Yes")
            waitText(user, "Try its built-in test call")
            screenshot(user, "ask")
            click(user, "Review ticket")
            user.locator("#impact").select_option("blocked")
            click(user, "Submit ticket")
            waitText(user, "Add information")
            waitText(user, "Collaboration support")
            screenshot(user, "ticket")
            refresh(agent)
            waitText(agent, "Microphone or meeting audio")
            screenshot(agent, "desk")
            action(agent, "detail")
            waitText(agent, "IT response")
            save(agent, "note", "Private IT note for the second line")
            refresh(user)
            assert (
                "Private IT note for the second line"
                not in user.locator("main").inner_text()
            )
            save(agent, "wait", "Is the input meter moving?")
            refresh(user)
            waitText(user, "Is the input meter moving?")
            user.locator("#reply").fill("The input meter moves only in Windows")
            click(user, "Add comment")
            waitText(user, "The input meter moves only in Windows")
            refresh(agent)
            waitText(agent, "The input meter moves only in Windows")
            save(
                agent,
                "resolve",
                "Selected the correct meeting input. Please check again.",
            )
            screenshot(agent, "itreply")
            refresh(user)
            waitText(user, "Did this fix")
            click(user, "Yes, close ticket")
            click(user, "Confirm")
            waitText(user, "Closed by you")
            user.locator("#ratingValue").select_option("5")
            click(user, "Save rating")
            waitText(user, "Employee rating")
            user.locator("#reopenText").fill("The original issue returned today")
            click(user, "Reopen ticket")
            click(user, "Confirm")
            waitText(user, "The original issue returned today")
            action(user, "home")
            action(user, "direct")
            user.locator("#desc").fill(
                "My VPN is connected but the internal site times out"
            )
            click(user, "Submit ticket")
            waitText(user, "Network support")
            action(user, "home")
            action(user, "service")
            user.locator("#service").select_option("access")
            user.locator("#desc").fill("Need read access to SharePoint for onboarding")
            click(user, "Submit service request")
            waitText(user, "Pending")
            refresh(agent)
            action(agent, "queue")
            click(agent, "Access to a resource")
            save(agent, "approve", "Owner review recorded")
            waitText(agent, "No permissions or software were changed")
            action(user, "contact")
            click(user, "Request callback")
            user.locator("#desc").fill("Laptop display has stopped working")
            click(user, "Submit callback request")
            waitText(user, "Callback requested")
            action(agent, "queue")
            waitText(agent, "Callback requested")
            screenshot(agent, "queue")
            action(agent, "insights")
            waitText(agent, "Service quality")
            screenshot(agent, "insights")
            agent.get_by_text("Endpoint console", exact=False).first.click()
            waitText(agent, "Incident review")
            action(user, "home")
            waitText(user, "Recent tickets")
            screenshot(user, "employee2")
            agent.locator('[data-do="page"][data-value="lab"]').click()
            agent.locator('[data-do="demo"][data-value="broken"]').click()
            agent.locator('[data-do="approve"]').click()
            agent.locator("#dyes").click()
            waitText(agent, "Functional verification failed on probe 2")
            agent.get_by_text("IT support queue", exact=False).first.click()
            waitText(agent, "Callback requested")
            for pg in [user, agent]:
                pg.set_viewport_size({"width": 390, "height": 860})
                check(pg)
            screenshot(user, "phone")
            screenshot(agent, "phone_it")
            action(user, "mine")
            check(user)
            action(user, "detail")
            check(user)
            assert not errors, errors
            b.close()
            print(
                "PASS. Employee and IT sessions, chat, direct, permissions, internal note, replies, close, feedback, reopen, callback, monitoring lab and responsive layout."
            )
    finally:
        proc.terminate()
        try:
            proc.wait(5)
        except subprocess.TimeoutExpired:
            proc.kill()
