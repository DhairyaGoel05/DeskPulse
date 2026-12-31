"""Outbound-only fleet publishing. No ticket text, instructions or event messages."""

import http.client
import json
import os
import re
import ssl
import secrets
import threading
import time
from urllib.parse import urlsplit
from pydantic import ValidationError
from .hub import ID, Report
from .fleet_policy import Decision, FRESH
from . import ticket_sync
from .notices import HEARTBEAT, Notice
from .detection import safe_for_start
from .support import MEASURABLE
from .components import FIELDS, sanitize


class ReportRejected(Exception):
    """This specific payload cannot be retried unchanged."""


class Sender:
    @classmethod
    def from_env(cls):
        try:
            return cls(
                *(
                    os.getenv("DESKPULSE_FLEET_" + key, "")
                    for key in ("URL", "ID", "KEY")
                )
            )
        except ValueError:
            raise ValueError(
                "Set DESKPULSE_FLEET_URL, DESKPULSE_FLEET_ID and DESKPULSE_FLEET_KEY for an enrolled device. See docs/Fleet.md."
            ) from None

    def __init__(self, url, device, token):
        parts = urlsplit(url)
        if (
            (
                parts.scheme != "https"
                and not (parts.scheme == "http" and parts.hostname == "127.0.0.1")
            )
            or not parts.hostname
            or parts.username
            or parts.password
            or parts.query
            or parts.fragment
            or parts.path not in ("", "/")
        ):
            raise ValueError(
                "Use an HTTPS fleet origin, or HTTP on 127.0.0.1 for local testing."
            )
        if not re.fullmatch(ID, device) or not re.fullmatch("[0-9a-f]{64}", token):
            raise ValueError("Supply the enrolled fleet ID and its individual token.")
        self.host, self.port, self.tls = (
            parts.hostname,
            parts.port,
            parts.scheme == "https",
        )
        self.token = token
        self.device = device
        self.scope = f"{parts.scheme}://{parts.netloc}/{device}"
        self.notice = None
        self.watch = False

    def close_notice(self):
        old, self.notice = self.notice, None
        if old:
            old.close()

    def connection(self):
        if self.tls:
            return http.client.HTTPSConnection(
                self.host, self.port, timeout=8, context=ssl.create_default_context()
            )
        return http.client.HTTPConnection(self.host, self.port, timeout=8)

    def confirm(self, decision):
        if decision.device != self.device:
            raise ValueError("Mismatched device")
        conn = self.connection()
        try:
            conn.request(
                "POST",
                "/v1/review-receipts",
                body=decision.model_dump_json().encode(),
                headers={
                    "Authorization": "Bearer " + self.token,
                    "Content-Type": "application/json",
                },
            )
            r = conn.getresponse()
            if r.status == 409:
                return False
            if (
                r.status != 200
                or json.loads(r.read(1024)).get("confirmed") != decision.request_id
            ):
                raise OSError("Decision receipt unconfirmed")
            return True
        finally:
            conn.close()

    def submit(self, report):
        if report.device != self.device:
            raise ValueError("Mismatched device")
        watch = self.watch and report.tickets and not report.review
        conn = self.connection()
        try:
            conn.request(
                "POST",
                "/v1/reports",
                body=report.model_dump_json().encode(),
                headers={
                    "Authorization": "Bearer " + self.token,
                    "Content-Type": "application/json",
                    **(
                        {"X-DeskPulse-Attempt": secrets.token_hex(16)}
                        if report.review
                        else {}
                    ),
                    **({"X-DeskPulse-Watch": "1"} if watch else {}),
                },
            )
            response = conn.getresponse()
            if response.status in (400, 409, 413, 415, 422):
                raise ReportRejected("HTTP " + str(response.status))
            if response.status != 200:
                raise OSError(f"Fleet HTTP {response.status}")
            streaming = watch and response.getheader("X-DeskPulse-Watch") == "1"
            ack = json.loads(
                response.readline(4096) if streaming else response.read(4096)
            )
            if ack.get("seq") != report.seq or ack.get("result") not in (
                "accepted",
                "duplicate",
            ):
                raise ValueError("Invalid fleet acknowledgement")
            closures = []
            for item in ack.get("closures", []):
                try:
                    close = ticket_sync.Ticket.model_validate(item)
                except ValidationError:
                    raise ValueError("Invalid ticket response") from None
                if close not in report.tickets or close in closures:
                    raise ValueError("Unmatched closure")
                closures.append(close)
            answer = None
            if "decision" in ack:
                try:
                    answer = Decision.model_validate(ack["decision"])
                except ValidationError:
                    raise ValueError("Invalid fleet decision") from None
                if (
                    not report.review
                    or answer.device != report.device
                    or answer.model_dump(exclude={"decision", "device"})
                    != report.review.model_dump()
                ):
                    raise ValueError("Decision does not match this report")
            self.close_notice()
            if streaming:
                self.notice = Notice(conn, response)
                conn = None
            return (answer, closures) if closures else answer
        finally:
            if conn is not None:
                conn.close()


class Publisher:
    def __init__(self, store, sender=None, decision_handler=None):
        self.decision_handler = decision_handler
        self.store = store
        self.sender = sender or Sender.from_env()
        self.scope = self.sender.scope
        self.sender.watch = True
        self.stop = threading.Event()
        self.task = threading.Thread(target=self.loop, name="fleet-uplink", daemon=True)
        self.state = "Waiting for Windows readings"
        with store.db() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS fleet_buffer(
                seq INTEGER PRIMARY KEY AUTOINCREMENT,scope TEXT NOT NULL,sampled INTEGER NOT NULL,body TEXT NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS fleet_close_receipts(
                scope TEXT,episode TEXT,body TEXT NOT NULL,PRIMARY KEY(scope,episode))""")
            db.execute("""CREATE TABLE IF NOT EXISTS fleet_decision_outbox(
                scope TEXT,request_id TEXT,body TEXT NOT NULL,expires INTEGER NOT NULL,
                retry INTEGER NOT NULL,PRIMARY KEY(scope,request_id))""")
            db.execute("""CREATE TABLE IF NOT EXISTS fleet_rejections(
                seq INTEGER PRIMARY KEY,scope TEXT NOT NULL,at INTEGER NOT NULL,reason TEXT NOT NULL)""")

    def enqueue(self, sample):
        # A quiet ticket alone never triggers polling. The one-bit hint asks
        # for a new authenticated sample and cannot authorize local closure.
        notice = self.sender.notice
        requested = bool(notice and notice.ready.wait(0.05))
        with self.store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            current = db.execute("""SELECT i.cid,i.kind,i.priority,i.payload,i.status,i.expires,i.last_event,i.quiet,r.ref,r.revision
            FROM incidents i LEFT JOIN requests r ON r.monitor_id=i.cid
            WHERE i.mode='live' AND i.dev=(SELECT v FROM settings WHERE k='alias')
            AND (i.status IN ('review','approval','analysis','executing')
                OR (i.status='quiet' AND r.status IN ('Open','In progress','Waiting')
                    AND r.paused_at IS NULL))""").fetchall()
            alerts = []
            tickets = []
            receipts = [
                json.loads(x[0])
                for x in db.execute(
                    "SELECT body FROM fleet_close_receipts WHERE scope=? ORDER BY episode LIMIT 4",
                    (self.scope,),
                )
            ]
            review = None
            for r in current:
                if r["status"] == "quiet" and r["kind"] in MEASURABLE:
                    continue
                if r["status"] == "quiet" and r["kind"] in ticket_sync.FAMILIES:
                    # A changed current count vetoes the offer even before a
                    # burst reaches its detection threshold. Power is tracked
                    # separately by Store.observe_events and the coverage check.
                    clear = {
                        "crash": sample.app,
                        "services": sample.scm,
                        "storage": sample.storage,
                    }.get(r["kind"], 0) == 0
                    if (
                        clear
                        and r["quiet"] >= 2
                        and not sample.gaps()
                        and r["last_event"]
                        and r["last_event"] <= sample.t
                    ):
                        tickets.append(
                            dict(
                                family=r["kind"],
                                episode=r["cid"],
                                ref=r["ref"],
                                revision=r["revision"],
                                last_event=r["last_event"],
                            )
                        )
                    if clear and ticket_sync.aged_out(r, sample.t, int(time.time())):
                        continue
                data = json.loads(r["payload"])
                if (
                    self.decision_handler
                    and r["kind"] == "search"
                    and r["status"] == "approval"
                    and data.get("central_id")
                    and data.get("central_scope") == self.scope
                    and data.get("confirmed_at") == sample.t
                    and sample.t < r["expires"]
                    and safe_for_start(sample)
                ):
                    review = dict(
                        action="start_search",
                        episode=r["cid"],
                        expires=r["expires"],
                        request_id=data["central_id"],
                    )
                component_key = FIELDS.get(r["kind"], ("",))[0]
                labels = sanitize(data["latest"].get("components")).get(
                    component_key, []
                )
                alerts.append(
                    dict(
                        episode=r["cid"],
                        family=r["kind"],
                        severity=r["priority"],
                        components=labels,
                    )
                )
            # Evaluate every reading locally. Send state changes on the next scan,
            # and a full heartbeat every 15 minutes while the state is stable.
            alerts.sort(key=lambda a: a["family"])
            if (
                len(alerts) != 1
                or db.execute("SELECT v FROM settings WHERE k='freeze'").fetchone()[0]
                != "0"
            ):
                review = None
            # A pending review polls on each *new scan*, even when the alert is unchanged.
            signature = json.dumps(
                [
                    bool(sample.gaps()),
                    alerts,
                    review,
                    tickets,
                    receipts,
                    sample.t if (review or (tickets and requested)) else None,
                ],
                sort_keys=True,
            )
            name = "fleet.last." + self.scope
            prev = db.execute("SELECT v FROM settings WHERE k=?", (name,)).fetchone()
            if prev:
                sent, previous = json.loads(prev["v"])
                if signature == previous and 0 <= sample.t - sent < HEARTBEAT:
                    return False
            db.execute(
                "INSERT OR REPLACE INTO settings(k,v) VALUES(?,?)",
                (name, json.dumps([sample.t, signature])),
            )
            seq = db.execute(
                "INSERT INTO fleet_buffer(scope,sampled,body) VALUES(?,?,'')",
                (self.scope, sample.t),
            ).lastrowid
            report = Report(
                device=self.sender.device,
                observed=sample.t,
                seq=seq,
                cpu=sample.cpu,
                ram=sample.ram,
                free=sample.free,
                partial=bool(sample.gaps()),
                alerts=alerts,
                review=review,
                tickets=tickets,
                closed=receipts,
            )
            db.execute(
                "UPDATE fleet_buffer SET body=? WHERE seq=?",
                (report.model_dump_json(), seq),
            )
            db.execute(
                "DELETE FROM fleet_buffer WHERE scope=? AND seq NOT IN (SELECT seq FROM fleet_buffer WHERE scope=? ORDER BY seq DESC LIMIT 120)",
                (self.scope, self.scope),
            )

        return True

    def confirm_pending(self):
        # A receipt has its own retry slot. Never rerun a repair to resend it.
        at = int(time.time())
        with self.store.db() as db:
            db.execute("DELETE FROM fleet_decision_outbox WHERE expires<=?", (at,))
            r = db.execute(
                "SELECT * FROM fleet_decision_outbox WHERE scope=? AND retry<=? ORDER BY expires LIMIT 1",
                (self.scope, at),
            ).fetchone()
        if not r:
            return
        try:
            result = self.sender.confirm(Decision.model_validate_json(r["body"]))
        except (ValueError, OSError, http.client.HTTPException):
            with self.store.db() as db:
                db.execute(
                    "UPDATE fleet_decision_outbox SET retry=? WHERE scope=? AND request_id=?",
                    (at + 5, self.scope, r["request_id"]),
                )
            return
        with self.store.db() as db:
            db.execute(
                "DELETE FROM fleet_decision_outbox WHERE scope=? AND request_id=?",
                (self.scope, r["request_id"]),
            )
        if not result:
            self.store.event(
                "SYSTEM", "Fleet", "Decision receipt no longer required by the hub."
            )

    def drain(self):
        self.confirm_pending()
        with self.store.db() as db:
            db.execute(
                "DELETE FROM fleet_buffer WHERE sampled<?", (int(time.time()) - 86400,)
            )
            row = db.execute(
                "SELECT * FROM fleet_buffer WHERE scope=? ORDER BY seq LIMIT 1",
                (self.scope,),
            ).fetchone()
        if not row:
            return False
        rejection = ""
        answer = None
        closures = []
        try:
            report = Report.model_validate_json(row["body"])
            if report.seq != row["seq"] or report.device != self.sender.device:
                raise ReportRejected("Mismatched queued report")
            answer = self.sender.submit(report)
            if isinstance(answer, tuple):
                answer, closures = answer
            # Preserve ordered telemetry. Never apply a verdict from the offline backlog.
            if int(time.time()) - report.observed > FRESH:
                answer, closures = None, []
        except ValidationError:
            rejection = "Invalid buffered report"
        except ReportRejected as exc:
            rejection = str(exc)
        with self.store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            if not rejection:
                for t in report.closed:
                    db.execute(
                        "DELETE FROM fleet_close_receipts WHERE scope=? AND episode=? AND body=?",
                        (self.scope, t.episode, t.model_dump_json()),
                    )
                if closures and not self.stop.is_set():
                    # A newer queued report may contain a partial scan or a
                    # recurrence. Let that report settle before changing a ticket.
                    latest = db.execute(
                        "SELECT max(seq) FROM fleet_buffer WHERE scope=?", (self.scope,)
                    ).fetchone()[0]
                    if (
                        latest == report.seq
                        and abs(int(time.time()) - report.observed) <= FRESH
                    ):
                        for t in closures:
                            if t in report.tickets:
                                ticket_sync.apply(db, t, self.scope, int(time.time()))
            if rejection:
                db.execute(
                    "INSERT OR IGNORE INTO fleet_rejections VALUES(?,?,?,?)",
                    (row["seq"], self.scope, int(time.time()), rejection),
                )
                db.execute(
                    """DELETE FROM fleet_rejections WHERE scope=? AND seq NOT IN (
                            SELECT seq FROM fleet_rejections WHERE scope=? ORDER BY seq DESC LIMIT 120)""",
                    (self.scope, self.scope),
                )
                # Allow a fresh snapshot of identical health after a permanent rejection.
                db.execute(
                    "DELETE FROM settings WHERE k=?", ("fleet.last." + self.scope,)
                )
            db.execute(
                "DELETE FROM fleet_buffer WHERE seq=? AND scope=?",
                (row["seq"], self.scope),
            )
        if rejection:
            self.state = f"Skipped report {row['seq']} · {rejection}"
            self.store.event("SYSTEM", "Fleet", self.state)
        else:
            self.state = "Acknowledged report " + str(row["seq"])
            if answer and self.decision_handler and not self.stop.is_set():
                try:
                    self.decision_handler(answer)
                except (ValueError, KeyError):
                    self.store.event(
                        "SYSTEM",
                        "Fleet",
                        "Discarded a stale or unmatched approval response.",
                    )
                else:
                    with self.store.db() as db:
                        db.execute(
                            "INSERT OR IGNORE INTO fleet_decision_outbox VALUES(?,?,?,?,0)",
                            (
                                self.scope,
                                answer.request_id,
                                answer.model_dump_json(),
                                answer.expires,
                            ),
                        )
                    self.confirm_pending()
        return True

    def loop(self):
        retry = 1
        while not self.stop.is_set():
            try:
                sent = self.drain()
                retry = 1
                self.stop.wait(0.2 if sent else 2)
            except Exception as exc:
                self.state = "Report pending · " + type(exc).__name__
                retry = min(120, retry * 2)
                self.stop.wait(retry)

    def close(self):
        self.stop.set()
        if self.task.is_alive():
            self.task.join(120)
        self.sender.close_notice()
