"""Optional live-browser regression for help centre symptoms, redaction and routing."""

import os
import socket
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from playwright.sync_api import expect, sync_playwright


def run():
    with TemporaryDirectory() as local:
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        env = {
            name: value
            for name, value in os.environ.items()
            if not name.startswith(("DESKPULSE_", "OPENAI_"))
        }
        env["LOCALAPPDATA"] = local
        proc = subprocess.Popen(
            [
                os.getenv("SMOKE_APP_PYTHON", sys.executable),
                "-u",
                "run.py",
                "--no-open",
                "--no-examples",
                "--manual",
                "--port",
                str(port),
            ],
            env=env,
            cwd=Path(__file__).resolve().parents[1],
            stdout=subprocess.PIPE,
            encoding="utf-8",
            errors="replace",
        )
        try:
            urls = (s.strip() for s in proc.stdout if s.startswith("http://127."))
            next(urls)
            employee = next(urls)
            with sync_playwright() as pw:
                browser = pw.chromium.launch(executable_path=os.getenv("SMOKE_BROWSER"))
                page = browser.new_page()
                page.goto(employee)

                def ask(text):
                    page.locator("#desc").fill(text)
                    page.get_by_role("button", name="Ask assistant").click()

                def submit():
                    for label in ("Review ticket", "Submit ticket"):
                        page.get_by_role("button", name=label, exact=True).click()
                    expect(
                        page.get_by_text("Add information", exact=True)
                    ).to_be_visible()

                ask("Login using Teams is slow")
                expect(
                    page.get_by_text("Sign-in and account recovery", exact=True)
                ).to_be_visible()
                submit()
                expect(page.locator("main")).to_contain_text("Identity services")
                print(
                    "PASS. Teams sign-in symptom reached Identity services.", flush=True
                )
                page.locator('[data-act="home"]').first.click()
                ask("Tried Welcome123 as password")
                expect(page.locator("#status")).to_contain_text("Remove payment")
                ask("My phone is lost")
                expect(page.locator("main")).to_contain_text("Security operations")
                submit()
                expect(page.locator("main")).to_contain_text(
                    "Contact security directly"
                )
                expect(page.locator("main")).to_contain_text("P2")
                print(
                    "PASS. Credential blocked and lost phone routed to Security operations."
                )
                browser.close()
        finally:
            proc.terminate()
            proc.wait(timeout=15)


if __name__ == "__main__":
    run()
