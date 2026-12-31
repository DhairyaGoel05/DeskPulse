"""Local desk for synthetic data. Real HTTPS is opt-in and separate from actuation."""

import http.client
import json
import os
import re
import sqlite3
import ssl
from urllib.parse import urlsplit

ID = re.compile(r"[a-zA-Z0-9_-]{1,80}")


class LocalDesk:
    mode = "demo"

    def __init__(self, path):
        self.db = sqlite3.connect(path)
        self.db.execute("""CREATE TABLE IF NOT EXISTS tickets
            (number INTEGER PRIMARY KEY, incident_key TEXT UNIQUE, priority TEXT, payload TEXT)""")

    def __call__(self, payload):
        cid = payload["incident_key"]
        with self.db:
            self.db.execute(
                """INSERT INTO tickets(incident_key,priority,payload) VALUES(?,?,?)
                 ON CONFLICT(incident_key) DO UPDATE SET priority=excluded.priority,payload=excluded.payload
                 WHERE excluded.priority < tickets.priority""",
                (cid, payload["case"]["priority"], json.dumps(payload)),
            )
            num = self.db.execute(
                "SELECT number FROM tickets WHERE incident_key=?", (cid,)
            ).fetchone()[0]
        return "LAB-" + str(num).zfill(4)


class Gateway:
    mode = "live"

    def __init__(self):
        url = urlsplit(os.environ.get("DESKPULSE_URL", ""))
        self.token = os.environ.get("DESKPULSE_TOKEN", "")
        if (
            url.scheme != "https"
            or not url.hostname
            or url.username
            or url.password
            or url.query
            or url.fragment
            or not self.token
            or any(c.isspace() for c in self.token)
        ):
            raise ValueError(
                "Set DESKPULSE_URL to a trusted HTTPS path and DESKPULSE_TOKEN to a valid token."
            )
        self.host, self.port, self.path = url.hostname, url.port or 443, url.path or "/"

    def __call__(self, payload):
        conn = http.client.HTTPSConnection(
            self.host, self.port, timeout=8, context=ssl.create_default_context()
        )
        try:
            conn.request(
                "POST",
                self.path,
                body=json.dumps(payload).encode("utf-8"),
                headers={
                    "Content-Type": "application/json",
                    "Idempotency-Key": payload["event_id"],
                    "Authorization": "Bearer " + self.token,
                },
            )
            response = conn.getresponse()
            if response.status not in (200, 201):
                raise ValueError("Gateway rejection")
            raw = response.read(4097)
            if len(raw) > 4096:
                raise ValueError("Unexpected reply")
            reply = json.loads(raw)
            if reply.get("event_id") != payload["event_id"]:
                raise ValueError("Incorrect acknowledgement")
            return reply["ticket_id"]
        finally:
            conn.close()


def deliver(db, sink, now, limit=4):
    rows = db.execute(
        """SELECT * FROM outbox WHERE mode=? AND receipt IS NULL AND attempts<5 AND after_ts<=?
                       ORDER BY rowid LIMIT ?""",
        (sink.mode, now, limit),
    ).fetchall()
    for r in rows:
        key = r["event_id"]
        # Charge the attempt first. If the process dies the same event ID can be retried.
        with db:
            db.execute(
                "UPDATE outbox SET attempts=attempts+1,after_ts=? WHERE event_id=?",
                (now + min(3600, 60 * 2 ** r["attempts"]), key),
            )
        try:
            p = json.loads(r["payload"])
            if p.get("mode") != sink.mode or p["event_id"] != key:
                raise ValueError("Invalid envelope")
            receipt = sink(p)
            if not isinstance(receipt, str) or not ID.fullmatch(receipt):
                raise ValueError("Invalid receipt")
            with db:
                db.execute(
                    "UPDATE outbox SET receipt=?,last_error=NULL WHERE event_id=?",
                    (receipt, key),
                )
        except Exception as exc:
            with db:
                db.execute(
                    "UPDATE outbox SET last_error=? WHERE event_id=?",
                    (type(exc).__name__, key),
                )
    return len(rows)
