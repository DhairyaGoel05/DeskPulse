"""Confirm, cancel and track group acknowledgements and ticket closures in an isolated fleet."""

import os
from pathlib import Path
import socket
import subprocess
import sys

from playwright.sync_api import sync_playwright, expect


def run():
    with socket.socket() as sk:
        sk.bind(("127.0.0.1", 0))
        port = sk.getsockname()[1]
    server = subprocess.Popen(
        [
            os.getenv("SMOKE_APP_PYTHON", sys.executable),
            "-u",
            "fleet.py",
            "demo",
            "--port",
            str(port),
            "--no-open",
        ],
        cwd=Path(__file__).resolve().parents[1],
        stdout=subprocess.PIPE,
        text=True,
        env={
            k: v
            for k, v in os.environ.items()
            if not k.startswith(("OPENAI_", "DESKPULSE_"))
        },
    )
    try:
        url = next(
            line.strip() for line in server.stdout if line.startswith("http://127.")
        )
        with sync_playwright() as pw:
            browser = pw.chromium.launch(
                executable_path=os.getenv("SMOKE_BROWSER"), args=["--disable-gpu"]
            )
            page = browser.new_page(viewport={"width": 1380, "height": 960})
            errors = []
            page.on("pageerror", lambda exc: errors.append(str(exc)))
            page.goto(url)

            def button(label):
                return page.get_by_role("button", name=label, exact=True)

            for label in ("Acknowledge all", "Close ticket"):
                page.once("dialog", lambda x: x.dismiss())
                button(label).click()
                expect(button(label)).to_be_visible()
            page.once("dialog", lambda x: x.accept())
            button("Acknowledge all").click()
            expect(page.locator("#notice")).to_contain_text("Acknowledged 2 open cases")
            expect(button("Acknowledge all")).to_have_count(0)
            button("View group").click()
            expect(
                page.get_by_role("cell", name="Acknowledged", exact=True)
            ).to_have_count(2)
            button("All incidents").click()
            expect(button("View group")).to_be_visible()
            page.once("dialog", lambda x: x.accept())
            button("Close ticket").click()
            expect(page.locator("#notice")).to_contain_text("Closure requested")
            page.locator("#mode").select_option("all")
            expect(page.locator("#rows tbody tr")).to_have_count(12)
            button("LAB-0002").click()
            expect(page.locator("#history")).to_contain_text("IT requested closure")
            expect(page.locator("#history")).to_contain_text(
                "Endpoint confirmed closure", timeout=22000
            )
            expect(button("Close ticket")).to_have_count(0)
            assert not errors, errors
            browser.close()
            print(
                "PASS. Group and ticket confirmations, cancellation, device acknowledgement history and closure receipt."
            )
    finally:
        server.terminate()
        try:
            server.wait(6)
        except subprocess.TimeoutExpired:
            server.kill()


if __name__ == "__main__":
    run()
