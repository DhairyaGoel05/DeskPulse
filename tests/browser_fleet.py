"""Optional browser check of the isolated central service."""

import os
from pathlib import Path
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
from playwright.sync_api import sync_playwright, expect

root = Path(__file__).resolve().parents[1]
dest = Path(os.getenv("SMOKE_REPORTS", str(root / "evidence" / "screens")))
dest.mkdir(exist_ok=True, parents=True)
with TemporaryDirectory() as temp:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(("DESKPULSE_", "OPENAI_"))
    }
    env.update(TMPDIR=temp, TEMP=temp, TMP=temp)
    svc = subprocess.Popen(
        [
            os.getenv("SMOKE_APP_PYTHON", sys.executable),
            "-u",
            "fleet.py",
            "demo",
            "--port",
            str(port),
            "--no-open",
        ],
        cwd=root,
        env=env,
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        link = next(x.strip() for x in svc.stdout if x.startswith("http://127."))
        with sync_playwright() as pw:
            browser = pw.chromium.launch(
                executable_path=os.environ.get("SMOKE_BROWSER"), args=["--disable-gpu"]
            )
            page = browser.new_page(viewport={"width": 1380, "height": 900})
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(link)
            expect(page.locator("tbody tr")).to_have_count(4)
            assert "#" not in page.url
            page.screenshot(path=dest / "fleet.png", full_page=True)
            page.get_by_role("button", name="View group").click()
            expect(page.locator("#rows tbody tr")).to_have_count(2)
            expect(page.locator("#rows")).to_contain_text("LAB-0004")
            page.locator("#backGroup").click()
            expect(page.locator("#rows tbody tr")).to_have_count(4)
            page.once("dialog", lambda dialog: dialog.accept())
            page.get_by_role("button", name="Approve once").click()
            expect(page.locator("#approvals")).to_contain_text("Approval recorded")
            page.get_by_role("button", name="Acknowledge", exact=True).first.click()
            expect(page.locator("tbody")).to_contain_text("Acknowledged")
            page.get_by_role("button", name="LAB-0001").first.click()
            expect(page.locator("#history")).to_contain_text("Acknowledged")
            page.get_by_text("Clear filter").click()
            expect(page.locator("tbody tr")).to_have_count(4)
            page.locator("#mode").select_option("all")
            expect(page.locator("tbody tr")).to_have_count(12)
            page.locator("#mode").select_option("stale")
            expect(page.locator("tbody tr")).to_have_count(1)
            assert not errors, errors
            browser.close()
            print(
                "PASS. Group drilldown, central vote, fleet receipts, filtered history, acknowledgment, late reports and inventory."
            )
    finally:
        svc.terminate()
        try:
            svc.wait(5)
        except subprocess.TimeoutExpired:
            svc.kill()
