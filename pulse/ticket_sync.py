"""Scoped, revision-checked closure of quiet monitor tickets. No repair capabilities."""

from typing import Literal

from fastapi import HTTPException
from pydantic import Field

from .fleet_policy import Model, ID, FRESH
from .support import log
from .notices import HEARTBEAT

WINDOW = 86400
FAMILIES = ("crash", "services", "storage", "power")
CLOSE_TTL = 900
SCHEMA = """
CREATE TABLE IF NOT EXISTS fleet_tickets(
 device TEXT NOT NULL REFERENCES fleet_devices(device),family TEXT NOT NULL, episode TEXT NOT NULL,
 ref TEXT NOT NULL,revision BIGINT NOT NULL,last_event BIGINT NOT NULL,requested BIGINT, PRIMARY KEY(device,family));
CREATE INDEX IF NOT EXISTS ticket_queue ON fleet_tickets(requested,device);
CREATE TABLE IF NOT EXISTS fleet_close_basis(
 device TEXT NOT NULL, family TEXT NOT NULL, seq BIGINT NOT NULL, PRIMARY KEY(device,family),
 FOREIGN KEY(device,family) REFERENCES fleet_tickets(device,family) ON DELETE CASCADE);
CREATE TABLE IF NOT EXISTS fleet_ticket_log(
 device TEXT NOT NULL REFERENCES fleet_devices(device),family TEXT NOT NULL,rev BIGINT NOT NULL,
 at BIGINT NOT NULL,event TEXT NOT NULL,episode TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS ticket_history ON fleet_ticket_log(device,at);
"""


class Ticket(Model):
    family: Literal["crash", "services", "storage", "power"]
    episode: str = Field(pattern=r"^DP-[0-9A-F]{14}$")
    ref: str = Field(pattern=r"^INC-[0-9A-F]{10}$")
    revision: int = Field(ge=1, le=2**53 - 1)
    last_event: int = Field(ge=1, le=2**53 - 1)


class Close(Ticket):
    device: str = Field(pattern=ID)
    confirmed: bool


def aged_out(row, observed, wall):
    """A future PC timestamp cannot shorten a safety window."""
    return bool(
        row["status"] == "quiet"
        and row["quiet"] >= 2
        and row["kind"] in ("crash", "services")
        and row["last_event"]
        and min(observed, wall) - row["last_event"] >= WINDOW
    )


def current(q, device):
    return {
        r["family"]: r
        for r in q("SELECT * FROM fleet_tickets WHERE device=?", (device,))
    }


def matches(row, t):
    return row and all(
        row[k] == getattr(t, k)
        for k in ("family", "episode", "ref", "revision", "last_event")
    )


def journal(q, device, t, at, event):
    # A PC may enroll after a crash has aged out. No active fleet case is required.
    q(
        "INSERT INTO fleet_ticket_log VALUES(?,?,?,?,?,?)",
        (device, t.family, t.revision, at, event + " · " + t.ref, t.episode),
    )


def sync(q, report, now):
    """Keep offers in sync without treating a lost or partial reading as a close receipt."""
    device = report.device
    prior = current(q, device)
    for t in report.closed:
        r = prior.get(t.family)
        if matches(r, t) and r["requested"] is not None:
            journal(q, device, t, now, "Endpoint confirmed closure")
            q(
                "DELETE FROM fleet_tickets WHERE device=? AND family=?",
                (device, t.family),
            )
            prior.pop(t.family)
    if report.partial:
        return
    for t in report.tickets:
        r = prior.pop(t.family, None)
        if matches(r, t):
            continue
        q(
            """INSERT INTO fleet_tickets(device,family,episode,ref,revision,last_event,requested)
             VALUES(?,?,?,?,?,?,NULL) ON CONFLICT(device,family) DO UPDATE SET
             episode=excluded.episode, ref=excluded.ref, revision=excluded.revision,
             last_event=excluded.last_event,requested=NULL""",
            (device, t.family, t.episode, t.ref, t.revision, t.last_event),
        )
    for family in prior:
        q("DELETE FROM fleet_tickets WHERE device=? AND family=?", (device, family))


def offers(q, now, device, offset):
    rows = q(
        """SELECT t.*,d.observed,d.partial FROM fleet_tickets t
              JOIN fleet_devices d ON t.device=d.device WHERE d.revoked=0 AND (?='' OR t.device=?)
              ORDER BY t.device,t.family LIMIT 51 OFFSET ?""",
        (device, device, offset),
    ).fetchall()
    return dict(
        tickets=[
            dict(
                r,
                fresh=not r["partial"] and abs(now - r["observed"]) <= FRESH,
                can_queue=not r["partial"]
                and -FRESH <= now - r["observed"] <= HEARTBEAT + FRESH,
                pending=r["requested"] is not None and now - r["requested"] < CLOSE_TTL,
            )
            for r in rows[:50]
        ],
        tickets_more=len(rows) > 50,
    )


def request(db, op, at):
    """The server can request closure only for a currently offered quiet incident."""
    with db.tx(True) as q:
        d = q(
            "SELECT * FROM fleet_devices WHERE device=?"
            + (" FOR UPDATE" if db.pool else ""),
            (op.device,),
        ).fetchone()
        if (
            not op.confirmed
            or not d
            or d["revoked"]
            or d["partial"]
            # Queue intent between heartbeats. Only a new, fresh sample can
            # carry the request back to the endpoint (see outstanding).
            or not -FRESH <= at - d["observed"] <= HEARTBEAT + FRESH
        ):
            raise HTTPException(409, "Check the current device state before closing.")
        change = q(
            """UPDATE fleet_tickets SET requested=? WHERE device=? AND family=? AND episode=? AND ref=?
                  AND revision=? AND last_event=? AND (requested IS NULL OR requested<=?)""",
            (
                at,
                op.device,
                op.family,
                op.episode,
                op.ref,
                op.revision,
                op.last_event,
                at - CLOSE_TTL,
            ),
        )
        if change.rowcount != 1:
            raise HTTPException(409, "Ticket changed or closure already requested.")
        q(
            """INSERT INTO fleet_close_basis VALUES(?,?,?) ON CONFLICT(device,family)
             DO UPDATE SET seq=excluded.seq""",
            (op.device, op.family, d["seq"]),
        )
        journal(q, op.device, op, at, "IT requested closure")


def outstanding(q, p, at):
    if p.partial or abs(at - p.observed) > FRESH:
        return []
    live = q(
        "SELECT 1 FROM fleet_devices WHERE device=? AND seq=? AND revoked=0",
        (p.device, p.seq),
    ).fetchone()
    if not live:
        return []
    candidates = current(q, p.device)
    bases = {
        r["family"]: r["seq"]
        for r in q(
            "SELECT family,seq FROM fleet_close_basis WHERE device=?", (p.device,)
        )
    }
    return [
        t.model_dump()
        for t in p.tickets
        if matches(candidates.get(t.family), t)
        and candidates[t.family]["requested"] is not None
        and t.family in bases
        and p.seq > bases[t.family]
        and p.observed + 5 >= candidates[t.family]["requested"]
        and 0 <= at - candidates[t.family]["requested"] < CLOSE_TTL
    ]


def apply(db, t, scope, at):
    """Caller holds the endpoint write transaction. Match the exact offer a second time."""
    changed = db.execute(
        """UPDATE requests SET status='Closed',updated=?,revision=revision+1,
         replied=coalesce(replied,?) WHERE ref=? AND monitor_id=? AND origin='monitor'
         AND owner='local' AND revision=? AND status IN ('Open','Waiting','In progress')
         AND paused_at IS NULL AND EXISTS (SELECT 1 FROM incidents i WHERE i.cid=requests.monitor_id
              AND i.dev=(SELECT v FROM settings WHERE k='alias') AND i.mode='live'
              AND i.kind=? AND i.status='quiet' AND i.quiet>=2 AND i.last_event=?)""",
        (at, at, t.ref, t.episode, t.revision, t.family, t.last_event),
    )
    if changed.rowcount != 1:
        return False
    log(
        db,
        t.ref,
        at,
        "Central IT",
        "Closed",
        "IT closed this event ticket after review. No device action was performed.",
    )
    db.execute(
        "INSERT INTO trail VALUES(NULL,?,?,?,?,0)",
        (t.episode, at, "Fleet", "Central IT closed " + t.ref),
    )
    db.execute(
        "INSERT OR REPLACE INTO fleet_close_receipts VALUES(?,?,?)",
        (scope, t.episode, t.model_dump_json()),
    )
    return True
