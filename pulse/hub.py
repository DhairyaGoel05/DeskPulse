"""Fleet reporting, incident correlation and scoped IT decisions."""

import hashlib
import secrets
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Literal
from fastapi import FastAPI, HTTPException, Request, Query
from fastapi.responses import FileResponse, JSONResponse
from fastapi.exceptions import RequestValidationError
from pydantic import Field, model_validator
from . import fleet_policy as policy, groups as crash_groups, ticket_sync
from .fleet_policy import ID, Model, Review, Decision
from .components import sanitize, FIELDS
from .catalog import KB
from .notices import Watches

STALE_SECONDS = 31 * 60
STATIC = Path(__file__).resolve().parents[1] / "ui"
SCHEMA = (
    """
CREATE TABLE IF NOT EXISTS fleet_devices(
 device TEXT PRIMARY KEY, digest TEXT NOT NULL UNIQUE, revoked INTEGER NOT NULL DEFAULT 0,
 seq BIGINT NOT NULL DEFAULT 0, observed BIGINT NOT NULL DEFAULT 0, received BIGINT NOT NULL DEFAULT 0,
 partial INTEGER NOT NULL DEFAULT 0, cpu REAL, ram REAL, free REAL, payload TEXT);
CREATE INDEX IF NOT EXISTS fleet_last ON fleet_devices(observed);
CREATE TABLE IF NOT EXISTS fleet_cases(
 device TEXT NOT NULL REFERENCES fleet_devices(device),family TEXT NOT NULL,
 severity TEXT NOT NULL, episode TEXT NOT NULL, opened BIGINT NOT NULL, last_seen BIGINT NOT NULL,
 component TEXT NOT NULL, state TEXT NOT NULL, revision BIGINT NOT NULL DEFAULT 1,
 PRIMARY KEY(device,family));
CREATE INDEX IF NOT EXISTS fleet_queue ON fleet_cases(state,severity,device);
CREATE TABLE IF NOT EXISTS fleet_events(
 device TEXT NOT NULL,family TEXT NOT NULL,rev BIGINT NOT NULL,at BIGINT NOT NULL,
 event TEXT NOT NULL,episode TEXT NOT NULL, PRIMARY KEY(device,family,rev));
"""
    + policy.SCHEMA
    + crash_groups.SCHEMA
    + ticket_sync.SCHEMA
)


class Alert(Model):
    family: str = Field(min_length=1, max_length=16)
    severity: Literal["P2", "P3"]
    episode: str = Field(pattern=r"^DP-[0-9A-F]{14}$")
    components: list[str] = Field(default_factory=list, max_length=3)

    @model_validator(mode="after")
    def check_components(self):
        if self.family not in KB:
            raise ValueError("Unknown family")
        k = FIELDS.get(self.family, ("",))[0]
        if self.components and (
            not k or sanitize({k: self.components}).get(k) != self.components
        ):
            raise ValueError("Invalid component")
        return self


class Report(Model):
    device: str = Field(pattern=ID)
    seq: int = Field(ge=1, le=2**53 - 1)
    observed: int = Field(gt=0, le=2**53 - 1)
    cpu: float | None = Field(ge=0, le=100)
    ram: float | None = Field(ge=0, le=100)
    free: float | None = Field(ge=0, le=100000000)
    partial: bool
    alerts: list[Alert] = Field(max_length=10)
    review: Review | None = None
    tickets: list[ticket_sync.Ticket] = Field(default_factory=list, max_length=4)
    closed: list[ticket_sync.Ticket] = Field(default_factory=list, max_length=4)

    @model_validator(mode="after")
    def valid_state(self):
        if len({a.family for a in self.alerts}) != len(self.alerts):
            raise ValueError("Duplicate family")
        if not self.partial and None in (self.cpu, self.ram, self.free):
            raise ValueError("Missing reading")
        if len({t.family for t in self.tickets}) != len(self.tickets) or (
            self.partial and self.tickets
        ):
            raise ValueError("Invalid event ticket list")
        by_family = {a.family: a.episode for a in self.alerts}
        for t in self.tickets:
            if t.last_event > self.observed or (
                t.family in by_family and by_family[t.family] != t.episode
            ):
                raise ValueError("Invalid event ticket binding")
            if t.family not in by_family and (
                t.family not in ("crash", "services")
                or self.observed - t.last_event < ticket_sync.WINDOW
            ):
                raise ValueError("This event is still a repair blocker")
        if self.review and (
            self.partial
            or len(self.alerts) != 1
            or self.alerts[0].family != "search"
            or self.alerts[0].episode != self.review.episode
            or self.cpu >= 80
            or self.ram >= 85
            or self.free <= 10
            or not self.observed
            < self.review.expires
            <= self.observed + policy.REVIEW_WINDOW + 300
        ):
            raise ValueError("Invalid review context")
        return self


class Ack(Model):
    device: str = Field(pattern=ID)
    family: str = Field(min_length=1, max_length=16)
    revision: int = Field(ge=1, le=2**53 - 1)


def digest(key):
    return hashlib.sha256(key.encode("ascii")).hexdigest()


class Database:
    """A pool per PostgreSQL API process, or a single-host SQLite pilot."""

    def __init__(self, path, dsn=None):
        self.path = path
        self.pool = None
        if dsn:
            from psycopg_pool import ConnectionPool
            from psycopg.rows import dict_row

            self.pool = ConnectionPool(
                dsn,
                kwargs={"row_factory": dict_row},
                open=True,
                min_size=1,
                max_size=16,
                timeout=10,
            )
            self.pool.wait(timeout=12)
        else:
            with self.tx() as query:
                query("PRAGMA journal_mode=WAL")
        with self.tx(write=True) as q:
            for sql in SCHEMA.split(";"):
                if sql.strip():
                    q(sql)
            crash_groups.bootstrap(q)

    @contextmanager
    def tx(self, write=False):
        if self.pool:
            with self.pool.connection() as c:
                yield lambda sql, params=(): c.execute(sql.replace("?", "%s"), params)
            return
        db = sqlite3.connect(self.path, timeout=15)
        db.row_factory = sqlite3.Row
        try:
            with db:
                if write:
                    db.execute("BEGIN IMMEDIATE")
                yield db.execute
        finally:
            db.close()

    def close(self):
        if self.pool:
            self.pool.close()

    def enroll(self, device):
        import re

        if not re.fullmatch(ID, device):
            raise ValueError("Use a pseudonymous ID, 3 to 48 letters, numbers, - or _.")
        key = secrets.token_hex(32)
        with self.tx(True) as q:
            cur = q(
                "INSERT INTO fleet_devices(device,digest) VALUES(?,?) ON CONFLICT(device) DO NOTHING",
                (device, digest(key)),
            )
            if not cur.rowcount:
                raise ValueError("Device already enrolled")
        return key

    def revoke(self, device):
        with self.tx(True) as q:
            if not q(
                "UPDATE fleet_devices SET revoked=1 WHERE device=?", (device,)
            ).rowcount:
                raise ValueError("Unknown device")

    def push(self, report, key, now):
        with self.tx(True) as q:
            device = report.device
            row = q(
                "SELECT digest,seq,observed,received,payload,revoked FROM fleet_devices WHERE device=?"
                + (" FOR UPDATE" if self.pool else ""),
                (device,),
            ).fetchone()
            if (
                not row
                or row["revoked"]
                or not secrets.compare_digest(row["digest"], digest(key))
            ):
                raise HTTPException(403, "No active enrollment.")
            payload = report.model_dump_json(
                exclude={
                    k for k in ("review", "tickets", "closed") if not getattr(report, k)
                }
            )
            if report.seq == row["seq"] and payload == row["payload"]:
                return "duplicate"
            if report.seq <= row["seq"] or report.observed < row["observed"]:
                raise HTTPException(409, "Stale or conflicting sequence.")
            if not now - 86400 <= report.observed <= now + 120:
                raise HTTPException(422, "Reading outside time window.")
            q(
                """UPDATE fleet_devices SET seq=?,observed=?,received=?,partial=?,cpu=?,ram=?,free=?,payload=?
                 WHERE device=?""",
                (
                    report.seq,
                    report.observed,
                    now,
                    int(report.partial),
                    report.cpu,
                    report.ram,
                    report.free,
                    payload,
                    device,
                ),
            )
            old = {
                r["family"]: r
                for r in q(
                    "SELECT * FROM fleet_cases WHERE device=?"
                    + (" FOR UPDATE" if self.pool else ""),
                    (device,),
                )
            }
            at = report.observed
            # Reconcile offers even when this PC enrolled with only quiet tickets
            # and now sends a complete snapshot with no alerts or tickets.
            if report.tickets or report.closed or (row["seq"] and not report.partial):
                ticket_sync.sync(q, report, now)
            if report.review or "search" in old:
                policy.sync_review(q, report, now, row)
            for a in report.alerts:
                previous = old.pop(a.family, None)
                labels = ", ".join(a.components)
                if a.family == "crash" and (
                    previous is None
                    or previous["episode"] != a.episode
                    or previous["state"] == "Cleared"
                    or labels != previous["component"]
                ):
                    policy.correlate(q, device, a, at)
                if previous is None:
                    q(
                        """INSERT INTO fleet_cases(device,family,severity,episode,opened,last_seen,component,state)
                         VALUES(?,?,?,?,?,?,?,'Open')""",
                        (device, a.family, a.severity, a.episode, at, at, labels),
                    )
                    rev, event = 1, "Opened"
                else:
                    changed = (
                        previous["episode"] != a.episode
                        or previous["state"] == "Cleared"
                    )
                    raised = a.severity < previous["severity"]
                    if not changed and not raised:
                        q(
                            "UPDATE fleet_cases SET last_seen=?,component=? WHERE device=? AND family=?",
                            (at, labels, device, a.family),
                        )
                        continue
                    rev = previous["revision"] + 1
                    event = "Returned" if changed else "Priority raised"
                    q(
                        """UPDATE fleet_cases SET state='Open',severity=?,episode=?,component=?,last_seen=?,opened=?,revision=?
                         WHERE device=? AND family=?""",
                        (
                            a.severity,
                            a.episode,
                            labels,
                            at,
                            at if changed else previous["opened"],
                            rev,
                            device,
                            a.family,
                        ),
                    )
                q(
                    "INSERT INTO fleet_events VALUES(?,?,?,?,?,?)",
                    (device, a.family, rev, at, event, a.episode),
                )
            if not report.partial:
                for family, r in old.items():
                    if r["state"] == "Cleared":
                        continue
                    rev = r["revision"] + 1
                    q(
                        "UPDATE fleet_cases SET state='Cleared',revision=? WHERE device=? AND family=?",
                        (rev, device, family),
                    )
                    q(
                        "INSERT INTO fleet_events VALUES(?,?,?,?,?,?)",
                        (device, family, rev, at, "Cleared", r["episode"]),
                    )
        return "accepted"

    def acknowledge(self, op, at):
        with self.tx(True) as q:
            updated = q(
                """UPDATE fleet_cases SET state='Acknowledged',revision=revision+1
                       WHERE device=? AND family=? AND revision=? AND state='Open'""",
                (op.device, op.family, op.revision),
            )
            if not updated.rowcount:
                raise HTTPException(409, "Refresh to see the latest state.")
            q(
                """INSERT INTO fleet_events SELECT device,family,revision,?,'Acknowledged',episode
              FROM fleet_cases WHERE device=? AND family=?""",
                (at, op.device, op.family),
            )

    def view(
        self,
        now,
        device="",
        offset=0,
        mode="active",
        parent="",
        review_offset=0,
        *,
        by_app=False,
        ticket_offset=0,
    ):
        source = crash_groups.source(by_app)
        with self.tx() as q:
            devices = dict(
                q(
                    """SELECT COUNT(*) AS enrolled,
             COUNT(CASE WHEN observed>=? THEN 1 END) AS online,
             COUNT(CASE WHEN observed>0 AND observed<? THEN 1 END) AS overdue,
             COUNT(CASE WHEN observed=0 THEN 1 END) AS pending FROM fleet_devices WHERE revoked=0""",
                    (now - STALE_SECONDS, now - STALE_SECONDS),
                ).fetchone()
            )
            stats = dict(
                q(
                    source
                    + """SELECT COUNT(DISTINCT device || ':' || family) AS active,
                    COUNT(DISTINCT CASE WHEN severity='P2' THEN device || ':' || family END) AS urgent,
                    COUNT(DISTINCT cluster) AS queue_count FROM incidents"""
                ).fetchone()
            )
            groups = [
                dict(r)
                for r in q("""SELECT c.family,COUNT(*) AS devices FROM fleet_cases c JOIN fleet_devices d
                      ON d.device=c.device WHERE c.state!='Cleared' AND d.revoked=0 GROUP BY c.family ORDER BY COUNT(*) DESC,c.family""")
            ]
            if mode == "active" and not device:
                if parent:
                    rows = [
                        dict(r)
                        for r in q(
                            source
                            + "SELECT * FROM incidents WHERE parent=? ORDER BY device LIMIT 51 OFFSET ?",
                            (parent, offset),
                        )
                    ]
                else:
                    rows = [dict(r) for r in q(source + crash_groups.QUEUE, (offset,))]
            else:
                args = []
                where = "WHERE d.revoked=0"
                if device:
                    where += " AND d.device=?"
                    args.append(device)
                if mode == "stale":
                    where += " AND d.observed>0 AND d.observed<?"
                    args.append(now - STALE_SECONDS)
                if mode == "active":
                    where += " AND c.state!='Cleared'"
                if mode == "all" or mode == "stale":
                    src = "fleet_devices d"
                    cols = "NULL AS family,NULL AS severity,NULL AS component,NULL AS state,NULL AS revision"
                    order = "d.observed,d.device"
                else:
                    src = "fleet_devices d JOIN fleet_cases c ON c.device=d.device"
                    cols = "c.family,c.severity,c.component,c.state,c.revision"
                    order = "c.severity,c.state DESC,d.device,c.family"
                rows = [
                    dict(r)
                    for r in q(
                        "SELECT d.device,d.observed,d.partial,d.cpu,d.ram,d.free,"
                        + cols
                        + " FROM "
                        + src
                        + " "
                        + where
                        + " ORDER BY "
                        + order
                        + " LIMIT 51 OFFSET ?",
                        (*args, offset),
                    )
                ]
            if by_app and not parent and mode == "active" and not device:
                for r in rows[:50]:
                    if r.get("parent") and r["members"] > 1 and r["open_members"]:
                        actual = crash_groups.opened(q, r["parent"])
                        r["open_members"] = len(actual)
                        r["snapshot"] = crash_groups.fingerprint(actual)
            events = (
                [
                    dict(r)
                    for r in q(
                        """SELECT * FROM fleet_events WHERE device=?
                           UNION ALL SELECT * FROM fleet_ticket_log WHERE device=?
                           ORDER BY at DESC,rev DESC,event ASC LIMIT 30""",
                        (device, device),
                    )
                ]
                if device
                else []
            )
            return dict(
                now=now,
                **devices,
                **stats,
                groups=groups,
                **policy.reviews(q, now, device, review_offset),
                **ticket_sync.offers(q, now, device, ticket_offset),
                rows=rows[:50],
                more=len(rows) > 50,
                events=events,
            )


def app_for(db, admin, demo=False):
    if not admin.isascii() or len(admin) < 32:
        raise ValueError("Missing operator key")
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    watches = Watches()

    def key(req):
        header = req.headers.get("authorization", "")
        if not header.startswith("Bearer "):
            raise HTTPException(401, "Authentication required.")
        token = header[7:]
        if not token.isascii() or not 32 <= len(token) <= 128:
            raise HTTPException(401, "Authentication required.")
        return token

    def staff(req):
        if not secrets.compare_digest(key(req), admin):
            raise HTTPException(403, "Operator authentication required.")

    @app.middleware("http")
    async def headers(req, call_next):
        if req.method == "POST":
            size = req.headers.get("content-length", "")
            if (
                not size.isdecimal()
                or len(size) > 5
                or int(size) > 8192
                or "transfer-encoding" in req.headers
            ):
                return JSONResponse(
                    {"error": "Invalid request length."}, status_code=413
                )
            if req.headers.get("content-type", "").split(";")[0] != "application/json":
                return JSONResponse({"error": "JSON required."}, status_code=415)
        response = await call_next(req)
        response.headers.update(
            {
                "Cache-Control": "no-store",
                "Referrer-Policy": "no-referrer",
                "X-Content-Type-Options": "nosniff",
                "Content-Security-Policy": "default-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'; object-src 'none'",
            }
        )
        return response

    @app.exception_handler(RequestValidationError)
    async def bad(req, exc):
        return JSONResponse({"error": "Rejected report or query."}, status_code=422)

    @app.post("/v1/review-receipts")
    def confirm_delivery(req: Request, p: Decision):
        with db.tx(True) as q:
            row = q(
                "SELECT digest,revoked FROM fleet_devices WHERE device=?"
                + (" FOR UPDATE" if db.pool else ""),
                (p.device,),
            ).fetchone()
            if (
                not row
                or row["revoked"]
                or not secrets.compare_digest(row["digest"], digest(key(req)))
            ):
                raise HTTPException(403, "No active enrollment.")
            policy.confirm(q, p, int(time.time()))
        return {"confirmed": p.request_id}

    @app.post("/v1/reports")
    def report(req: Request, p: Report):
        now = int(time.time())
        result = {"result": db.push(p, key(req), now), "seq": p.seq}
        if p.tickets:
            # Subscribe before reading the queue to avoid a lost wake-up.
            watch = (
                not p.review
                and req.headers.get("x-deskpulse-watch") == "1"
                and abs(now - p.observed) <= policy.FRESH
            )
            notice = watches.register(p.device) if watch else None
            try:
                with db.tx() as q:
                    closings = ticket_sync.outstanding(q, p, now)
                    if closings:
                        result["closures"] = closings
                    pending = bool(
                        notice
                        and q(
                            """SELECT 1 FROM fleet_tickets WHERE device=?
                        AND requested>?""",
                            (p.device, now - ticket_sync.CLOSE_TTL),
                        ).fetchone()
                    )
                if notice and not closings:
                    if pending:
                        watches.notify(p.device)
                    stream = watches.response(p.device, notice, result)
                    notice = None
                    return stream
            finally:
                if notice:
                    watches.forget(p.device, notice)
        if p.review:
            with db.tx(True) as q:
                if db.pool:
                    q(
                        "SELECT device FROM fleet_devices WHERE device=? FOR UPDATE",
                        (p.device,),
                    ).fetchone()
                attempt = req.headers.get("x-deskpulse-attempt", "")
                if len(attempt) != 32 or any(
                    ch not in "0123456789abcdef" for ch in attempt
                ):
                    attempt = ""
                decision = policy.decision_for(q, p, now, attempt)
                if decision:
                    result["decision"] = decision
        return result

    @app.post("/v1/decision")
    def decision(req: Request, p: Decision):
        staff(req)
        policy.decide(db, p, int(time.time()))
        return {"saved": True}

    @app.get("/v1/overview")
    def dashboard(
        req: Request,
        device: str = Query("", max_length=48),
        offset: int = Query(0, ge=0, le=1000000),
        mode: Literal["active", "history", "all", "stale"] = "active",
        parent: str = Query("", pattern=r"^(?:GRP-[0-9A-F]{14})?$"),
        review_offset: int = Query(0, ge=0, le=1000000),
        ticket_offset: int = Query(0, ge=0, le=1000000),
    ):
        staff(req)
        return {
            **db.view(
                int(time.time()),
                device,
                offset,
                mode,
                parent,
                review_offset,
                by_app=True,
                ticket_offset=ticket_offset,
            ),
            "demo": demo,
        }

    @app.post("/v1/tickets/close")
    def close_ticket(req: Request, p: ticket_sync.Close):
        staff(req)
        ticket_sync.request(db, p, int(time.time()))
        watches.notify(p.device)
        return {"queued": True}

    @app.post("/v1/groups/ack")
    def ack_group(req: Request, p: crash_groups.GroupAck):
        staff(req)
        return {"acknowledged": crash_groups.acknowledge(db, p, int(time.time()))}

    @app.post("/v1/ack")
    def ack(req: Request, p: Ack):
        staff(req)
        db.acknowledge(p, int(time.time()))
        return {"saved": True}

    @app.get("/")
    def index():
        return FileResponse(STATIC / "fleet.html")

    @app.get("/ui/{name}")
    def asset(name: str):
        if name not in ("fleet.js", "support.css"):
            raise HTTPException(404)
        return FileResponse(STATIC / name)

    return app
