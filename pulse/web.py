"""Loopback-only interactive console. One pilot operator, no fleet administration endpoint."""

import json
import os
import secrets
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.exceptions import RequestValidationError
from .portal import endpoints, DeskWorker
from pydantic import BaseModel, ConfigDict, Field

from fleet_replay import replay

from .catalog import KB, VERSION, article
from .store import compact, now
from .telemetry import SCENARIOS
from .toolbox import READS

STATIC = Path(__file__).resolve().parents[1] / "ui"


class Input(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


class Run(Input):
    scenario: str = Field(max_length=18)


class Decision(Input):
    nonce: str = Field(pattern=r"^[a-f0-9]{32}$")
    decision: Literal["approve", "reject"]


class Toggle(Input):
    value: bool


class Question(Input):
    question: str = Field(min_length=2, max_length=300)


class Feedback(Input):
    label: Literal["useful", "false_alarm", "uncertain"]


class Worker:
    def __init__(self, ops):
        self.ops = ops
        self.stop = threading.Event()
        self.watching = False
        self.last = ""
        self.next_at = 0
        self.fleet = False
        self.thread = threading.Thread(target=self.run, name="monitor", daemon=True)

    def run(self):
        while not self.stop.wait(3):
            try:
                if self.watching and time.monotonic() >= self.next_at:
                    self.next_at = time.monotonic() + 60
                    try:
                        self.last = self.ops.scan()["result"]
                    except ValueError:
                        self.last = "Waiting for the next observation window."
                    except Exception as e:
                        self.last = "Observation unavailable: " + type(e).__name__
                self.ops.reconcile(startup=False)
            except Exception as e:
                self.last = "Maintenance fault: " + type(e).__name__


def create_app(
    ops,
    key,
    port=8765,
    run_worker=True,
    employees=None,
    auto_monitor=False,
    send_requests=False,
):
    employees = employees or {}
    if not key or key in employees or any(not k or not v for k, v in employees.items()):
        raise ValueError("Invalid role configuration")
    showcase = ops.store.showcase
    if showcase and (auto_monitor or send_requests):
        raise ValueError("The walkthrough is isolated.")
    desk = DeskWorker(ops.store, send_requests)
    worker = Worker(ops)
    worker.watching = bool(auto_monitor and os.name == "nt")
    store = ops.store

    @asynccontextmanager
    async def lifetime(app):
        if run_worker:
            worker.thread.start()
            desk.start()
            if ops.publisher:
                ops.publisher.task.start()
        yield
        worker.stop.set()
        if run_worker:
            desk.close()
            worker.thread.join(timeout=130)
            if ops.publisher:
                ops.publisher.close()

    app = FastAPI(
        title="DeskPulse AI",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifetime,
    )
    app.include_router(endpoints(ops, worker, desk))
    valid_origin = f"http://127.0.0.1:{port}"

    @app.middleware("http")
    async def access(request: Request, call_next):
        def deny(code):
            return JSONResponse(
                {"error": "Untrusted request or expired console session."},
                status_code=code,
            )

        if request.headers.get("host") != f"127.0.0.1:{port}":
            return deny(403)
        if request.headers.get("origin", valid_origin) != valid_origin:
            return deny(403)
        if request.url.path.startswith("/api/"):
            auth = request.headers.get("x-desk-key", "")
            if not auth.isascii() or not auth or len(auth) > 160:
                return deny(401)
            is_staff = secrets.compare_digest(auth, key)
            owner = next(
                (v for k, v in employees.items() if secrets.compare_digest(auth, k)),
                None,
            )
            if not is_staff and not owner:
                return deny(401)
            if not is_staff and not request.url.path.startswith("/api/support/"):
                return deny(403)
            request.state.owner = None if is_staff else owner
            if request.method == "POST":
                if (
                    request.headers.get("content-type", "").split(";")[0]
                    != "application/json"
                ):
                    return deny(415)
                length = request.headers.get("content-length", "")
                if (
                    not length.isdecimal()
                    or len(length) > 5
                    or int(length)
                    > (12288 if request.url.path.startswith("/api/support/") else 2048)
                ):
                    return deny(413)
        response = await call_next(request)
        response.headers.update(
            {
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
                "Referrer-Policy": "no-referrer",
                "X-Frame-Options": "DENY",
                "Content-Security-Policy": "default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'; object-src 'none'",
            }
        )
        return response

    @app.exception_handler(PermissionError)
    async def restricted(request: Request, exc):
        return JSONResponse({"error": "Access denied for this role."}, status_code=403)

    @app.exception_handler(RequestValidationError)
    async def invalid(request: Request, exc):
        # Do not echo the submitted text or credentials in a validation response.
        return JSONResponse(
            {"error": "Check the input fields and retry."}, status_code=422
        )

    @app.exception_handler(KeyError)
    async def no_case(request, exc):
        return JSONResponse({"error": "Case unavailable."}, status_code=404)

    @app.exception_handler(ValueError)
    async def conflict(request, exc):
        return JSONResponse({"error": str(exc)[:165]}, status_code=409)

    @app.get("/")
    def index():
        return FileResponse(STATIC / "index.html")

    @app.get("/help")
    @app.get("/desk")
    def support_home():
        return FileResponse(STATIC / "support.html")

    @app.get("/ui/{name}")
    def asset(name: str):
        if name not in ("app.js", "style.css", "support.js", "support.css"):
            raise KeyError()
        return FileResponse(STATIC / name)

    @app.get("/api/overview")
    def overview():
        cases = store.recent()
        fields = (
            "cid",
            "mode",
            "dev",
            "kind",
            "scenario",
            "opened",
            "changed",
            "status",
            "priority",
            "finding",
            "receipt",
            "specialist",
            "tokens",
            "engine",
            "expires",
        )
        cases = [{k: r.get(k) for k in fields} for r in cases]
        alias = store.get("alias")
        history = store.history(alias)
        return {
            "cases": cases,
            "alias": alias,
            "now": now(),
            "history": history,
            "health": json.loads(store.get("last_health", "{}")),
            "windows": os.name == "nt" and not showcase,
            "showcase": showcase,
            "watching": worker.watching,
            "monitor": worker.last,
            "uplink": ops.publisher.state if ops.publisher else "",
            "freeze": store.get("freeze") == "1",
            "search": ops.allow_search and time.monotonic() < ops.search_deadline,
            "index": ops.allow_index,
            "cloud": ops.advisor.enabled,
            "model": ops.advisor.model,
            "gateway": ops.gateway is not None,
            "scenarios": SCENARIOS,
            "tools": READS,
            "policy": VERSION,
            "kb": [article(k) for k in KB],
            "fleet": json.loads(store.get("fleet", "null")),
            "lab": json.loads(store.get("lab", "null")),
            "stats": store.rows("""SELECT COUNT(*) AS attempts,
             SUM(CASE WHEN receipt IS NULL THEN 1 ELSE 0 END) AS pending FROM outbox""")[
                0
            ],
            "events": store.rows("SELECT * FROM trail ORDER BY n DESC LIMIT 80"),
        }

    @app.get("/api/cases/{cid}")
    def case(cid: str):
        return store.detail(cid)

    @app.get("/api/cases/{cid}/export")
    def export(cid: str):
        r = store.detail(cid)
        for k in ("nonce", "chat", "central_scope", "central_id"):
            r.pop(k, None)
        r["outbound"] = [
            json.loads(x["payload"])
            for x in store.rows("SELECT payload FROM outbox WHERE case_id=?", cid)
        ]
        return r

    @app.post("/api/demo")
    def simulate(p: Run):
        if p.scenario not in SCENARIOS:
            raise ValueError("Choose a listed test.")
        result = ops.demo(p.scenario)
        store.set("lab", compact({**result, "scenario": p.scenario}))
        return result

    @app.post("/api/cases/{cid}/decision")
    def decision(cid: str, p: Decision):
        return ops.decide(cid, p.nonce, p.decision)

    @app.post("/api/cases/{cid}/question")
    def question(cid: str, p: Question):
        return ops.chat(cid, p.question)

    @app.post("/api/cases/{cid}/feedback")
    def feedback(cid: str, p: Feedback):
        store.case(cid)
        with store.db() as db:
            db.execute(
                "INSERT OR REPLACE INTO feedback VALUES(?,?,?)", (cid, p.label, now())
            )
        store.event(cid, "Feedback", "Operator label: " + p.label)
        return {"saved": True}

    @app.post("/api/freeze")
    def freeze(p: Toggle):
        store.set("freeze", "1" if p.value else "0")
        store.event(
            "SYSTEM",
            "Policy",
            "Execution frozen" if p.value else "Freeze released by local operator",
        )
        return {"freeze": p.value}

    @app.post("/api/scan")
    def scan(p: Input):
        if showcase or os.name != "nt":
            raise ValueError("Live collection requires Windows.")
        return ops.scan()

    @app.post("/api/watch")
    def watch(p: Toggle):
        if showcase or os.name != "nt":
            raise ValueError("Monitoring needs Windows.")
        worker.watching = p.value
        worker.next_at = 0
        store.event("SYSTEM", "Monitor", "Started" if p.value else "Stopped")
        return {"watching": p.value}

    @app.post("/api/showcase/disk")
    def disk_preview(p: Input):
        from .showcase import disk

        return disk(ops)

    @app.post("/api/fleet")
    def fleet(p: Input):
        if worker.fleet:
            raise ValueError("Replay already in progress.")
        worker.fleet = True
        try:
            result = replay(60000)
            store.set("fleet", compact(result))
            store.event(
                "FLEET",
                "Correlation",
                "Local simulation completed • 60,000 synthetic endpoints",
            )
            return result
        finally:
            worker.fleet = False

    return app
