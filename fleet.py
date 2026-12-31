"""Standalone DeskPulse central server. Independent of the Windows endpoint process."""

import argparse
import os
import secrets
import threading
import time
import webbrowser
from contextlib import nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory

import uvicorn
from pulse.hub import Database, app_for, Report
from pulse.uplink import Sender


def sample_clients(db, url):
    now = int(time.time())
    pending = None
    event_ticket = None
    for i in range(12):
        device = f"LAB-{i + 1:04d}"
        client = Sender(url, device, db.enroll(device))
        if i == 11:
            continue
        alerts = []
        if i < 5:
            family, priority, components = [
                ("storage", "P2", ["Harddisk1"]),
                ("services", "P3", ["Print Spooler"]),
                ("search", "P3", []),
                ("crash", "P3", ["Editor.exe"]),
                ("crash", "P3", ["Editor.exe"]),
            ][i]
            alerts = [
                dict(
                    family=family,
                    severity=priority,
                    components=components,
                    episode="DP-" + f"{i + 1:014X}",
                )
            ]
        report = Report(
            device=device,
            seq=1,
            observed=now - (2300 if i == 10 else i * 6),
            cpu=22 + i,
            ram=42 + i,
            free=43 + i,
            partial=False,
            alerts=alerts,
            tickets=[
                dict(
                    family="services",
                    episode=alerts[0]["episode"],
                    ref="INC-0000000002",
                    revision=1,
                    last_event=now - 7200,
                )
            ]
            if i == 1
            else [],
            review=dict(
                action="start_search",
                episode=alerts[0]["episode"],
                expires=now + 900,
                request_id=secrets.token_hex(16),
            )
            if i == 2
            else None,
        )
        client.submit(report)
        if report.review:
            pending = (client, report)
        if report.tickets:
            event_ticket = (client, report)
    return pending, event_ticket


def ticket_fixture(server, client, report):
    """Act as one synthetic ticket owner to exercise the close receipt in the demo."""
    while not server.should_exit:
        time.sleep(3)
        if server.should_exit:
            break
        report = report.model_copy(
            update={"seq": report.seq + 1, "observed": int(time.time())}
        )
        try:
            result = client.submit(report)
            if result and isinstance(result, tuple) and result[1] == report.tickets:
                client.submit(
                    report.model_copy(
                        update={
                            "seq": report.seq + 1,
                            "alerts": [],
                            "closed": report.tickets,
                            "tickets": [],
                        }
                    )
                )
                return
        except (OSError, ValueError):
            break


def hold_fixture(server, client, report):
    """Keep a synthetic review fresh. No service or endpoint executor exists in this demo."""
    while not server.should_exit:
        time.sleep(45)
        at = int(time.time())
        if server.should_exit or at >= report.review.expires:
            break
        report = report.model_copy(update={"seq": report.seq + 1, "observed": at})
        try:
            decision = client.submit(report)
            if decision:
                # Receipt only. This demo has no live service or repair grant.
                client.confirm(decision)
                break
        except (OSError, ValueError):
            break


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("command", choices=("serve", "demo", "enroll", "revoke"))
    p.add_argument("device", nargs="?")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8866)
    p.add_argument("--cert")
    p.add_argument("--key")
    p.add_argument("--no-open", action="store_true")
    a = p.parse_args()
    demo = a.command == "demo"
    local = a.host == "127.0.0.1"
    if demo and (not local or a.cert or a.key):
        p.error("Demo is isolated on loopback.")
    if bool(a.cert) != bool(a.key) or not 1024 <= a.port <= 65535:
        p.error("Use a valid port and both TLS files.")
    if a.command in ("enroll", "revoke") and not a.device:
        p.error("Provide a device alias.")
    if a.command in ("serve", "demo") and a.device:
        p.error("Unexpected device argument.")
    dsn = None if demo else os.getenv("DESKPULSE_DATABASE_URL")
    admin = None if demo else os.getenv("DESKPULSE_FLEET_ADMIN")
    if not local and not (a.cert and a.key and admin and dsn):
        p.error(
            "Non-loopback serving requires HTTPS, PostgreSQL and a configured operator key."
        )
    root = Path(os.getenv("LOCALAPPDATA", Path.home())) / "DeskPulseHub-v4.1"
    with TemporaryDirectory() if demo else nullcontext(root) as folder:
        Path(folder).mkdir(parents=True, exist_ok=True)
        db = Database(Path(folder) / "fleet.db", dsn)
        try:
            if a.command == "enroll":
                # Only the token is printed. Capture stdout in the deployment secret store.
                print(db.enroll(a.device))
                return
            if a.command == "revoke":
                db.revoke(a.device)
                return
            admin = admin or secrets.token_hex(32)
            url = ("https://" if a.cert else "http://") + a.host + ":" + str(a.port)
            app = app_for(db, admin, demo)
            server = uvicorn.Server(
                uvicorn.Config(
                    app,
                    host=a.host,
                    port=a.port,
                    proxy_headers=False,
                    timeout_graceful_shutdown=5,
                    access_log=False,
                    log_level="warning",
                    ssl_keyfile=a.key,
                    ssl_certfile=a.cert,
                )
            )

            def show():
                for _ in range(300):
                    if server.started:
                        if demo:
                            pending, example = sample_clients(db, url)
                            threading.Thread(
                                target=ticket_fixture,
                                args=(server, *example),
                                daemon=True,
                            ).start()
                            threading.Thread(
                                target=hold_fixture,
                                args=(server, *pending),
                                daemon=True,
                            ).start()
                        if local:
                            print(
                                "Private fleet operator URL. Keep it out of shared screenshots.",
                                url + "/#" + admin,
                                sep="\n",
                                flush=True,
                            )
                            if not a.no_open:
                                webbrowser.open_new_tab(url + "/#" + admin)
                        else:
                            print(
                                "Fleet HTTPS server ready. Use the operator URL with your provisioned key.",
                                flush=True,
                            )
                        return
                    time.sleep(0.05)

            task = threading.Thread(target=show, daemon=True)
            task.start()
            server.run()
            task.join(timeout=10)
        except ValueError as exc:
            p.error(str(exc))
        finally:
            db.close()


if __name__ == "__main__":
    main()
