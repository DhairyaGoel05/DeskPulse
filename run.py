"""Local console launcher and opt-in Windows evidence capture."""

import os
import time

# Keep both local and cloud mode free of automatic LangSmith trace export.
for name in list(os.environ):
    if name.startswith(("LANGCHAIN_", "LANGSMITH_")):
        os.environ.pop(name, None)
os.environ["LANGSMITH_TRACING"] = "false"
import argparse
import json
import logging
import platform
import secrets
import threading
import webbrowser
from contextlib import contextmanager, nullcontext
from tempfile import TemporaryDirectory
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
DATA = Path(os.getenv("LOCALAPPDATA", Path.home())) / "DeskPulseHybrid-v4.1"
logging.getLogger("mcp").setLevel(logging.ERROR)


@contextmanager
def exclusive(root):
    root.mkdir(exist_ok=True, parents=True)
    with (root / "active.lock").open("a+b") as f:
        if not f.tell():
            f.write(b"0")
            f.flush()
        f.seek(0)
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise SystemExit("Close the other DeskPulse AI instance first.")
        yield


def evidence(n):
    if os.name != "nt":
        raise SystemExit("Evidence capture needs a real Windows host.")
    return capture_evidence(n, HERE / "evidence")


def capture_evidence(n, out):
    from contextlib import closing
    from dataclasses import asdict, replace
    from importlib.metadata import version
    from tempfile import TemporaryDirectory

    from pulse import windows
    from pulse.catalog import extra
    from pulse.detection import analyse
    from pulse.report import render
    from pulse.telemetry import capture
    from pulse.workflow import Operations

    syntax = windows.doctor()
    out.mkdir(exist_ok=True)
    rows = []
    power = []
    for i in range(n):
        started = time.monotonic()
        s, h = capture()
        if h.get("unexpected_24h") is None:
            s = replace(s, partial=tuple(s.partial) + ("power",))
        rows.append(s)
        power.append(h.get("unexpected_24h"))
        print("Sample", i + 1, "/", n, "Coverage:", s.gaps() or "complete", flush=True)
        if i + 1 < n:
            time.sleep(max(1, 60 - time.monotonic() + started))
    # Evaluate observed windows in an isolated, no-effect environment with a local-only outbox.
    with TemporaryDirectory() as folder, closing(Operations(folder)) as ops:
        traces = []
        for i, s in enumerate(rows):
            ops.window(
                "LOCAL-TEST",
                "live",
                "windows",
                rows[max(0, i - 120) : i + 1],
                {
                    "unexpected_24h": power[i],
                    "index_missing": False,
                    "input_rejected": False,
                },
            )
        for item in ops.store.recent():
            r = ops.store.detail(item["cid"])
            traces.append(
                {"family": r["kind"], "state": r["status"], "steps": r["steps"]}
            )
        claims = len(ops.store.rows("SELECT cid FROM claims"))
        if claims:
            raise RuntimeError("Evidence capture attempted an unexpected operation")
    findings, model = analyse(rows)
    findings.extend(extra({"unexpected_24h": power[-1]}))
    data = {
        "source": "native Windows read-only",
        "captured_at": datetime.now(timezone.utc).isoformat(),
        "windows_build": platform.version(),
        "python": platform.python_version(),
        "versions": {k: version(k) for k in ["fastapi", "langgraph", "mcp"]},
        "observations": [asdict(x) for x in rows],
        "unexpected_shutdowns_24h": power,
        "model": model,
        "findings": [asdict(x) for x in findings],
        "gaps": [x.gaps() for x in rows],
        "script_syntax": syntax,
        "claims": claims,
        "no_actions": True,
        "tickets_sent": 0,
        "graph_cases": traces,
        "scope": "Native sampling with local graph replay and no allowed effects. Does not certify repairs, external integrations or fleet capacity.",
    }
    path = out / ("Windows-" + str(int(time.time())) + ".json")
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    report = path.with_suffix(".html")
    report.write_text(render(data), encoding="utf-8")
    print("Inspect both files before sharing:", path, report, sep="\n")
    return data


def configure_ai():
    """Read only the two documented AI variables when AI is explicitly enabled."""
    from dotenv import dotenv_values

    for path in (DATA.parent / "DeskPulse.env", HERE / ".env"):
        if path.is_file():
            values = dotenv_values(path, encoding="utf-8-sig", interpolate=False)
            for name in ("OPENAI_API_KEY", "DESKPULSE_MODEL"):
                value = (values.get(name) or "").strip()
                if value:
                    os.environ.setdefault(name, value)
    api_key = os.environ.get("OPENAI_API_KEY", "")
    if (
        not api_key
        or any(c.isspace() for c in api_key)
        or api_key in ("replace-me", "your_actual_openai_api_key")
    ):
        raise ValueError(
            "Set OPENAI_API_KEY in %LOCALAPPDATA%\\DeskPulse.env or the .env beside run.py. See README.md."
        )
    os.environ.setdefault("DESKPULSE_MODEL", "gpt-6-luna")
    if not os.environ.get("DESKPULSE_MODEL", "").strip():
        raise ValueError("Set DESKPULSE_MODEL in your environment or DeskPulse.env.")


def main():
    p = argparse.ArgumentParser(allow_abbrev=False)
    p.add_argument(
        "mode",
        nargs="?",
        default="serve",
        choices=["serve", "evidence", "doctor", "mcp-demo"],
    )
    p.add_argument(
        "--samples", type=int, default=5, choices=range(1, 121), metavar="1-120"
    )
    p.add_argument("--port", type=int, default=8765)
    for flag in [
        "no-open",
        "no-examples",
        "showcase",
        "enable-search",
        "enable-index",
        "send-tickets",
        "send-requests",
        "manual",
        "fleet",
        "fleet-approvals",
        "employee-only",
        "tray",
        "ai",
    ]:
        p.add_argument("--" + flag, action="store_true")
    a = p.parse_args()
    if a.fleet_approvals and (
        not a.fleet
        or not a.enable_search
        or a.employee_only
        or a.manual
        or a.mode != "serve"
    ):
        p.error(
            "--fleet-approvals requires --fleet --enable-search and automatic monitoring."
        )
    if a.showcase and (
        a.mode != "serve"
        or a.fleet
        or a.tray
        or a.employee_only
        or a.send_requests
        or a.send_tickets
        or a.ai
        or a.enable_search
        or a.enable_index
    ):
        p.error(
            "Use the walkthrough with no live grants, tray, external connections or other modes."
        )
    if a.mode == "evidence":
        return evidence(a.samples)
    if a.mode == "doctor":
        if os.name != "nt":
            raise SystemExit("Run doctor on Windows.")
        from pulse import windows

        return windows.doctor()
    if a.mode == "mcp-demo":
        from dataclasses import asdict

        from pulse.detection import analyse
        from pulse.telemetry import synth
        from pulse.toolbox import server

        rows, h = synth("forecast", int(time.time()))
        f, m = analyse(rows)
        return server(
            dict(
                latest=asdict(rows[-1]),
                model=m,
                finding=asdict(f[0]),
                health=h,
                prior={"count": 0},
            )
        ).run(transport="stdio")
    if not 1024 <= a.port <= 65535:
        p.error("Port must be between 1024 and 65535")
    if a.employee_only and any([a.enable_search, a.enable_index, a.send_tickets]):
        p.error(
            "Employee-only mode does not permit repair grants or device ticket forwarding."
        )
    if a.tray and os.name != "nt":
        p.error("The notification area launcher is Windows-only.")
    try:
        if a.ai:
            configure_ai()
        if a.fleet:
            from pulse.uplink import Sender

            sender = Sender.from_env()
    except (ValueError, OSError) as exc:
        p.error(
            str(exc)
            if isinstance(exc, ValueError) and not isinstance(exc, UnicodeError)
            else "Unable to read AI settings. Save the configuration as UTF-8."
        )

    import uvicorn

    from pulse.web import create_app
    from pulse.workflow import Operations

    folder = (
        TemporaryDirectory(prefix="DeskPulse-preview-")
        if a.showcase
        else nullcontext(DATA)
    )
    with folder as root, exclusive(Path(root)):
        ops = Operations(root, a.enable_search, a.enable_index, a.send_tickets, a.ai)
        try:
            if a.fleet:
                from pulse.uplink import Publisher

                ops.publisher = Publisher(
                    ops.store,
                    sender,
                    ops.central_decision if a.fleet_approvals else None,
                )
                print("Fleet publishing is enabled for the enrolled Windows profile.")
            if a.showcase:
                from pulse.showcase import seed

                seed(ops)
                print(
                    "Synthetic walkthrough. This session is temporary. No Windows collection."
                )
            if (
                not a.no_examples
                and not a.employee_only
                and not ops.store.get("seeded")
            ):
                # Built-in examples are always local, even when --ai is passed.
                from pulse.reasoning import Advisor

                chosen = ops.advisor
                ops.advisor = Advisor(False)
                for x in ("burst", "storage", "novel", "cache", "forecast", "approval"):
                    ops.demo(x)
                ops.advisor = chosen
                ops.store.set("seeded", "1")
            key = secrets.token_urlsafe(32)
            employee_key = secrets.token_urlsafe(32)
            app = create_app(
                ops,
                key,
                a.port,
                employees={employee_key: "local"},
                auto_monitor=not a.manual and not a.showcase,
                send_requests=a.send_requests,
            )
            base = f"http://127.0.0.1:{a.port}"
            staff_url = base + "/desk#" + key
            employee_url = base + "/help#" + employee_key
            print("Private session links. Do not share this terminal or the URLs.")
            if not a.employee_only:
                print("IT support and monitoring", staff_url, sep="\n")
            print("Employee portal", employee_url, sep="\n", flush=True)
            http = uvicorn.Server(
                uvicorn.Config(
                    app,
                    host="127.0.0.1",
                    port=a.port,
                    log_level="warning",
                    access_log=False,
                    proxy_headers=False,
                    workers=1,
                )
            )
            if not a.no_open:

                def launch():
                    for _ in range(150):
                        if http.started:
                            if not a.employee_only:
                                webbrowser.open_new_tab(staff_url)
                            webbrowser.open_new_tab(employee_url)
                            return
                        time.sleep(0.1)

                threading.Thread(target=launch, daemon=True).start()
            stop_icon = None
            try:
                if a.tray:
                    from pulse.tray import start

                    stop_icon = start(http, employee_url, ops.store)
                http.run()
            finally:
                if stop_icon:
                    stop_icon()
        finally:
            ops.close()


if __name__ == "__main__":
    main()
