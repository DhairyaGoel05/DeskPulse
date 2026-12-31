"""Each write has a short-lived SQLite transaction. Never hold it over model or OS calls."""

import json
import sqlite3
import time
import uuid
from .components import detail as component_detail
from .support import (
    TARGETS,
    MEASURABLE,
    SCHEMA as SUPPORT,
    from_monitor,
    migrate,
    clear_monitor,
)
from contextlib import contextmanager
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings(k TEXT PRIMARY KEY,v TEXT);
CREATE TABLE IF NOT EXISTS observations(dev TEXT,t INTEGER,payload TEXT,PRIMARY KEY(dev,t));
CREATE TABLE IF NOT EXISTS incidents(
 cid TEXT PRIMARY KEY,dev TEXT,mode TEXT,kind TEXT,scenario TEXT,status TEXT,
 opened INTEGER,changed INTEGER,expires INTEGER,priority TEXT,payload TEXT,
 quiet INTEGER DEFAULT 0);
CREATE UNIQUE INDEX IF NOT EXISTS one_active ON incidents(dev,kind)
 WHERE status IN ('analysis','approval','executing','review');
CREATE TABLE IF NOT EXISTS trail(
 n INTEGER PRIMARY KEY,cid TEXT,at INTEGER,agent TEXT,detail TEXT,ms INTEGER);
CREATE TABLE IF NOT EXISTS claims(
 cid TEXT PRIMARY KEY,dev TEXT,capability TEXT,at INTEGER,version TEXT);
CREATE TABLE IF NOT EXISTS outbox(
 event_id TEXT PRIMARY KEY,case_id TEXT,mode TEXT,payload TEXT,attempts INTEGER DEFAULT 0,
 after_ts INTEGER DEFAULT 0,receipt TEXT,last_error TEXT);
CREATE TABLE IF NOT EXISTS feedback(cid TEXT PRIMARY KEY,label TEXT,at INTEGER);
CREATE TABLE IF NOT EXISTS messages(n INTEGER PRIMARY KEY,cid TEXT,topic TEXT,answer TEXT,at INTEGER);
"""


def now():
    return int(time.time())


def compact(x):
    return json.dumps(x, separators=(",", ":"), allow_nan=False)


def token():
    return uuid.uuid4().hex


def decode(row):
    r = dict(row)
    if "payload" in r:
        r.update(json.loads(r.pop("payload")))
    return r


class Store:
    def __init__(self, folder):
        self.showcase = False
        self.root = Path(folder).resolve()
        self.root.mkdir(exist_ok=True, parents=True)
        self.path = self.root / "operations.db"
        with self.db() as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.executescript(SCHEMA + SUPPORT)
            migrate(conn)
            if "last_event" not in {
                r[1] for r in conn.execute("PRAGMA table_info(incidents)")
            }:
                conn.execute("ALTER TABLE incidents ADD COLUMN last_event INTEGER")
                for row in conn.execute(
                    "SELECT cid,payload,opened,last_read FROM incidents WHERE kind IN ('crash','services','storage','power')"
                ):
                    # Older versions did not retain each positive. Start conservatively.
                    known = json.loads(row["payload"])["latest"]["t"]
                    conn.execute(
                        "UPDATE incidents SET last_event=? WHERE cid=?",
                        (max(known, row["last_read"] or 0), row["cid"]),
                    )

            conn.execute(
                "INSERT OR IGNORE INTO settings VALUES ('alias',?)",
                ("WIN-" + token()[:8].upper(),),
            )
            conn.execute("INSERT OR IGNORE INTO settings VALUES ('freeze','0')")

    @contextmanager
    def db(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def rows(self, q, *a):
        with self.db() as db:
            return [dict(r) for r in db.execute(q, a)]

    def get(self, k, default=None):
        r = self.rows("SELECT v FROM settings WHERE k=?", k)
        return r[0]["v"] if r else default

    def set(self, k, v):
        with self.db() as db:
            db.execute("INSERT OR REPLACE INTO settings VALUES (?,?)", (k, v))

    def event(self, cid, agent, msg, ms=0):
        with self.db() as db:
            db.execute(
                "INSERT INTO trail(cid,at,agent,detail,ms) VALUES(?,?,?,?,?)",
                (cid, now(), agent, msg, int(ms)),
            )

    def case(self, cid):
        r = self.rows("SELECT * FROM incidents WHERE cid=?", cid)
        if not r:
            raise KeyError("Unknown case")
        return decode(r[0])

    def detail(self, cid):
        r = self.case(cid)
        r["steps"] = self.rows(
            "SELECT at,agent,detail,ms FROM trail WHERE cid=? ORDER BY n", cid
        )
        r["tickets"] = self.rows(
            "SELECT event_id,receipt,attempts,last_error FROM outbox WHERE case_id=? ORDER BY rowid",
            cid,
        )
        r["feedback"] = self.rows("SELECT label FROM feedback WHERE cid=?", cid)
        r["chat"] = self.rows(
            "SELECT topic,answer,at FROM messages WHERE cid=? ORDER BY n DESC LIMIT 6",
            cid,
        )[::-1]
        return r

    def recent(self):
        return [
            decode(r)
            for r in self.rows("""SELECT i.*, (SELECT receipt FROM outbox WHERE case_id=i.cid
          ORDER BY rowid DESC LIMIT 1) AS receipt FROM incidents i ORDER BY CASE status WHEN 'approval' THEN 0
          WHEN 'executing' THEN 1 WHEN 'analysis' THEN 2 ELSE 3 END,changed DESC,rowid DESC LIMIT 120""")
        ]

    def update(self, cid, status=None, **extra):
        with self.db() as db:
            r = db.execute(
                "SELECT payload,status FROM incidents WHERE cid=?", (cid,)
            ).fetchone()
            data = json.loads(r[0])
            data.update(extra)
            db.execute(
                "UPDATE incidents SET status=?,changed=?,payload=? WHERE cid=?",
                (status or r[1], now(), compact(data), cid),
            )

    def reserve(self, cid, action, version):
        r = self.case(cid)
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            if (
                db.execute("SELECT v FROM settings WHERE k='freeze'").fetchone()[0]
                != "0"
            ):
                return False
            if db.execute(
                "SELECT 1 FROM claims WHERE cid=? OR (dev=? AND capability=? AND at>?)",
                (cid, r["dev"], action, now() - 86400),
            ).fetchone():
                return False
            if db.execute(
                "SELECT status FROM incidents WHERE cid=?", (cid,)
            ).fetchone()[0] not in ("analysis", "approval"):
                return False
            db.execute(
                "INSERT INTO claims VALUES (?,?,?,?,?)",
                (cid, r["dev"], action, now(), version),
            )
            db.execute(
                "UPDATE incidents SET status='executing',changed=? WHERE cid=?",
                (now(), cid),
            )
            return True

    def escalate(self, cid, reason):
        r = self.case(cid)
        key = cid + "-" + r["priority"]
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM outbox WHERE event_id=?", (key,)).fetchone():
                return
            db.execute(
                "INSERT INTO trail(cid,at,agent,detail,ms) VALUES(?,?,?,?,0)",
                (cid, now(), "Escalation", reason),
            )
            trace = [
                dict(x)
                for x in db.execute(
                    "SELECT at,agent,detail FROM trail WHERE cid=? ORDER BY n", (cid,)
                )
            ]
            info = component_detail(r["kind"], r["latest"])
            if info and info not in r["finding"]["evidence"]:
                r["finding"]["evidence"] += " " + info
            data = json.loads(
                db.execute(
                    "SELECT payload FROM incidents WHERE cid=?", (cid,)
                ).fetchone()[0]
            )
            data.update(finding=r["finding"], gate=reason)
            r["gate"] = reason
            db.execute(
                "UPDATE incidents SET payload=? WHERE cid=?", (compact(data), cid)
            )
            if r.get("followup"):
                db.execute(
                    "INSERT INTO trail VALUES(NULL,?,?,?,?,0)",
                    (cid, now(), "IT follow-up", r["followup"]),
                )
            root, event = from_monitor(db, r, now(), showcase=self.showcase)
            envelope = dict(
                event_type=event,
                episode=cid,
                schema=2,
                mode=r["mode"],
                incident_key=root,
                event_id=key,
                reason=reason,
                case={
                    **r["finding"],
                    "device": r["dev"],
                    "followup": r.get("followup", ""),
                    "priority": r["priority"],
                    "opened": r["opened"],
                },
                observed=r["latest"],
                runbook=r.get("kb"),
                audit=trace,
            )
            db.execute(
                "INSERT INTO outbox(event_id,case_id,mode,payload) VALUES(?,?,?,?)",
                (key, cid, r["mode"], compact(envelope)),
            )
            db.execute(
                "UPDATE incidents SET status='review',changed=? WHERE cid=?",
                (now(), cid),
            )

    def observe_events(self, dev, sample, health):
        """Even an isolated event below the ticket threshold resets the safety clock."""
        readings = {
            "crash": sample.app,
            "services": sample.scm,
            "storage": sample.storage,
            "power": health.get("unexpected_24h"),
        }
        with self.db() as db:
            for kind, value in readings.items():
                if value:
                    db.execute(
                        """UPDATE incidents SET last_event=?,quiet=0 WHERE dev=? AND kind=?
                      AND (status='review' OR (status='quiet' AND cid IN (SELECT monitor_id FROM requests
                      WHERE status IN ('Open','Waiting','In progress'))))
                      AND (last_event IS NULL OR last_event<?)""",
                        (sample.t, dev, kind, sample.t),
                    )
                else:
                    db.execute(
                        """UPDATE incidents SET quiet=CASE WHEN ? THEN
                     CASE WHEN last_read IS NOT NULL AND ?-last_read BETWEEN 45 AND 125 THEN min(2,quiet+1) ELSE 1 END
                     ELSE 0 END, last_read=? WHERE dev=? AND kind=? AND status='quiet' AND quiet<2
                     AND (last_read IS NULL OR last_read<?) AND last_event<?""",
                        (
                            value == 0 and not sample.gaps(),
                            sample.t,
                            sample.t,
                            dev,
                            kind,
                            sample.t,
                            sample.t,
                        ),
                    )

    def mark_observation(self, cid, sample_time, quiet):
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            r = db.execute(
                "SELECT * FROM incidents WHERE cid=? AND status='review'", (cid,)
            ).fetchone()
            if r is None:
                return
            previous = r["last_read"] or json.loads(r["payload"])["latest"]["t"]
            if sample_time <= previous:
                return
            count = (
                ((r["quiet"] if 45 <= sample_time - previous <= 125 else 0) + 1)
                if quiet
                else 0
            )
            db.execute(
                "UPDATE incidents SET quiet=?,last_read=?,status=? WHERE cid=?",
                (count, sample_time, "quiet" if count >= 2 else "review", cid),
            )
            if count < 2:
                return
            at = now()
            if r["kind"] not in MEASURABLE:
                db.execute(
                    "INSERT INTO trail VALUES(NULL,?,?,?,?,0)",
                    (
                        cid,
                        at,
                        "Monitor",
                        "Signal aged out. Recovery is unverified. IT deadlines remain active.",
                    ),
                )
                return
            note = "Condition cleared after two healthy readings. IT retains closure authority."
            db.execute(
                "INSERT INTO trail VALUES(NULL,?,?,?,?,0)", (cid, at, "Monitor", note)
            )
            root = clear_monitor(db, cid, at)
            if not root:
                return
            previous_event = db.execute(
                "SELECT payload FROM outbox WHERE case_id=? ORDER BY rowid DESC LIMIT 1",
                (cid,),
            ).fetchone()
            if previous_event:
                payload = json.loads(previous_event[0])
                key = cid + "-cleared"
                payload.update(
                    incident_key=root,
                    episode=cid,
                    event_id=key,
                    event_type="cleared",
                    reason=note,
                    cleared_at=at,
                )
                db.execute(
                    "INSERT INTO outbox(event_id,case_id,mode,payload) VALUES (?,?,?,?)",
                    (key, cid, r["mode"], compact(payload)),
                )

    def correct_clock(self, dev, at):
        """Discard future measurements. Keep case history and attempt limits."""
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("DELETE FROM observations WHERE dev=? AND t>?", (dev, at))
            db.execute(
                """UPDATE incidents SET last_read=?,quiet=0 WHERE dev=? AND status='review'
                    AND (last_read>? OR changed>? OR last_read IS NULL)""",
                (at - 1, dev, at, at),
            )
            for r in db.execute(
                """SELECT * FROM requests WHERE (opened>? OR updated>?)
                      AND status IN ('Open','Waiting','In progress')""",
                (at, at),
            ).fetchall():
                reply, fix = TARGETS[r["priority"]]
                db.execute(
                    """UPDATE requests SET reply_due=min(reply_due,?),fix_due=min(fix_due,?),
                  paused_at=min(paused_at,?),updated=?,revision=revision+1 WHERE ref=?""",
                    (at + reply, at + fix, at, at, r["ref"]),
                )
            db.execute(
                """UPDATE outbox SET after_ts=? WHERE after_ts>? AND receipt IS NULL AND attempts<5""",
                (at, at + 3600),
            )
        self.event(
            "SYSTEM",
            "Collector",
            "Clock moved backwards. Future samples discarded and time windows restarted.",
        )

    def record(self, dev, s):
        with self.db() as db:
            db.execute(
                "INSERT OR IGNORE INTO observations VALUES(?,?,?)",
                (dev, s["t"], compact(s)),
            )
            db.execute(
                "DELETE FROM observations WHERE dev=? AND t<?", (dev, s["t"] - 7200)
            )

    def history(self, dev):
        return [
            json.loads(r["payload"])
            for r in self.rows(
                "SELECT payload FROM observations WHERE dev=? ORDER BY t", dev
            )
        ]
