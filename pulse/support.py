"""Local support record, roles, policy, deadlines and the monitor-to-IT bridge."""

import json
import re
import uuid
from .intake import ARTICLES, SERVICES, TEAMS, classify, clean

# Response and resolution targets in elapsed seconds. Production needs an agreed calendar.
TARGETS = {"P2": (900, 7200), "P3": (14400, 86400), "P4": (86400, 259200)}
ACTIVE = ("Open", "In progress", "Waiting")
OWNER = "local"
SCHEMA = """
CREATE TABLE IF NOT EXISTS requests(
 ref TEXT PRIMARY KEY,owner TEXT NOT NULL,origin TEXT NOT NULL,kind TEXT NOT NULL,
 category TEXT NOT NULL,title TEXT NOT NULL,body TEXT NOT NULL,impact TEXT NOT NULL,
 team TEXT NOT NULL,priority TEXT NOT NULL,status TEXT NOT NULL,opened INTEGER NOT NULL,
 updated INTEGER NOT NULL,reply_due INTEGER NOT NULL,fix_due INTEGER NOT NULL,
 replied INTEGER,escalation INTEGER DEFAULT 0,assignee TEXT DEFAULT '',
 monitor_id TEXT UNIQUE, snapshot TEXT,approval TEXT NOT NULL,
 rating INTEGER,revision INTEGER NOT NULL DEFAULT 1,signature TEXT NOT NULL,
 external INTEGER NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS requests_owner ON requests(owner,updated);
CREATE INDEX IF NOT EXISTS requests_due ON requests(status,reply_due,fix_due);
CREATE UNIQUE INDEX IF NOT EXISTS same_open_request ON requests(owner,signature)
 WHERE status IN ('Open','In progress','Waiting');
CREATE TABLE IF NOT EXISTS updates(
 seq INTEGER PRIMARY KEY,ref TEXT NOT NULL,at INTEGER NOT NULL,
 actor TEXT NOT NULL,event TEXT NOT NULL,body TEXT NOT NULL,internal INTEGER NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS updates_ref ON updates(ref,seq);
CREATE TABLE IF NOT EXISTS receipts(
 principal TEXT,nonce TEXT,ref TEXT,PRIMARY KEY(principal,nonce));
CREATE TABLE IF NOT EXISTS seen(owner TEXT, ref TEXT, seq INTEGER, PRIMARY KEY(owner,ref));
"""


def log(db, ref, at, actor, event, body, internal=False):
    db.execute(
        "INSERT INTO updates(ref,at,actor,event,body,internal) VALUES(?,?,?,?,?,?)",
        (ref, at, actor, event, body, int(internal)),
    )


def allocate(
    db,
    owner,
    at,
    origin,
    kind,
    cat,
    title,
    body,
    impact,
    team,
    priority,
    signature,
    monitor=None,
    snapshot=None,
    external=False,
):
    ref = ("REQ" if kind == "service" else "INC") + "-" + uuid.uuid4().hex[:10].upper()
    t1, t2 = TARGETS[priority]
    db.execute(
        """INSERT INTO requests(ref,owner,origin,kind,category,title,body,impact,
       team,priority,status,opened,updated,reply_due,fix_due,monitor_id,snapshot,approval,signature,external)
       VALUES(?,?,?,?,?,?,?,?,?,?,'Open',?,?,?,?,?,?,?,?,?)""",
        (
            ref,
            owner,
            origin,
            kind,
            cat,
            title,
            body,
            impact,
            team,
            priority,
            at,
            at,
            at + t1,
            at + t2,
            monitor,
            json.dumps(snapshot) if snapshot else None,
            "Pending" if kind == "service" else "N/A",
            signature,
            int(external),
        ),
    )
    log(db, ref, at, "System", "Created", f"Assigned to {team}. Priority {priority}.")
    return ref


# Healthy measurements can verify a recovery. Silent event logs cannot.
MEASURABLE = frozenset({"space", "load", "search", "coverage"})


def migrate(db):
    """Non-destructive upgrade of a v3 profile. Preserve local and remote references."""
    added = "paused_at" not in {r[1] for r in db.execute("PRAGMA table_info(requests)")}
    if added:
        db.execute("ALTER TABLE requests ADD COLUMN paused_at INTEGER")
    if "last_read" not in {r[1] for r in db.execute("PRAGMA table_info(incidents)")}:
        db.execute("ALTER TABLE incidents ADD COLUMN last_read INTEGER")
    db.execute("""CREATE TABLE IF NOT EXISTS monitor_links(
            cid TEXT PRIMARY KEY,ref TEXT NOT NULL,root_cid TEXT NOT NULL)""")
    db.execute("""INSERT OR IGNORE INTO monitor_links SELECT monitor_id,ref,monitor_id
                FROM requests WHERE monitor_id IS NOT NULL""")
    if added:
        for row in db.execute("""SELECT i.cid,i.changed FROM incidents i JOIN requests r ON i.cid=r.monitor_id
                         WHERE i.status='quiet' AND r.status IN ('Open','Waiting','In progress')""").fetchall():
            clear_monitor(db, row[0], row[1])

    # Repair invalid pauses inherited from older databases, preserving original targets.
    for row in db.execute("""SELECT r.ref,r.monitor_id,i.kind FROM requests r
        JOIN incidents i ON i.cid=r.monitor_id
        WHERE r.origin='monitor' AND r.paused_at IS NOT NULL
        AND r.status IN ('Open','Waiting','In progress')""").fetchall():
        if row["kind"] in MEASURABLE:
            continue
        at = db.execute("SELECT CAST(strftime('%s','now') AS INTEGER)").fetchone()[0]
        db.execute(
            """UPDATE requests SET paused_at=NULL, updated=?, revision=revision+1 WHERE ref=?""",
            (at, row["ref"]),
        )
        log(
            db,
            row["ref"],
            at,
            "System",
            "SLA restored",
            "The event window ended without evidence of recovery. Original deadlines apply. Review any previous clearance sent to IT.",
        )
        db.execute(
            """UPDATE outbox SET attempts=5,last_error='Superseded by SLA correction'
               WHERE event_id=? AND receipt IS NULL""",
            (row["monitor_id"] + "-cleared",),
        )


def clear_monitor(db, cid, at):
    """Pause the linked monitor referral without closing a human report."""
    incident = db.execute("SELECT kind FROM incidents WHERE cid=?", (cid,)).fetchone()
    if not incident or incident["kind"] not in MEASURABLE:
        return None
    r = db.execute(
        """SELECT r.ref,l.root_cid FROM requests r JOIN monitor_links l ON l.cid=r.monitor_id
        WHERE r.monitor_id=? AND r.origin='monitor' AND r.paused_at IS NULL
        AND r.status IN ('Open','Waiting','In progress')""",
        (cid,),
    ).fetchone()
    if not r:
        return None
    db.execute(
        "UPDATE requests SET paused_at=?,updated=?,revision=revision+1 WHERE ref=?",
        (at, at, r["ref"]),
    )
    log(
        db,
        r["ref"],
        at,
        "Monitor",
        "Condition cleared",
        "Two separate healthy readings. Response and resolution clocks paused pending IT review.",
    )
    return r["root_cid"]


def from_monitor(db, r, at, showcase=False):
    """Return a stable external incident key across linked device episodes."""
    cid = r["cid"]
    if (
        r["mode"] != ("demo" if showcase else "live")
        or (showcase and r["dev"] != "LAB-PREVIEW")
        or r["dev"]
        != db.execute("SELECT v FROM settings WHERE k='alias'").fetchone()[0]
    ):
        return cid, "opened"
    f = r["finding"]
    key = r["kind"]
    prior = db.execute(
        """SELECT q.*, l.root_cid FROM requests q
          JOIN incidents i ON q.monitor_id=i.cid
          JOIN monitor_links l ON q.monitor_id=l.cid
          WHERE q.owner=? AND q.origin='monitor' AND i.dev=? AND i.mode=? AND i.kind=?
          AND (q.monitor_id=? OR q.status IN ('Open','In progress','Waiting'))
          ORDER BY (q.monitor_id=?) DESC,q.updated DESC LIMIT 1""",
        (OWNER, r["dev"], r["mode"], key, cid, cid),
    ).fetchone()
    if prior:
        ref = prior["ref"]
        same = prior["monitor_id"] == cid
        if same and r["priority"] >= prior["priority"]:
            return prior["root_cid"], "updated"
        closed = prior["status"] not in ACTIVE
        priority = min(prior["priority"], r["priority"])
        rt, ft = TARGETS[priority]
        paused = (
            max(0, at - prior["paused_at"]) if prior["paused_at"] is not None else 0
        )
        # Keep time already spent on this ticket. A higher severity can shorten a target.
        db.execute(
            """UPDATE requests SET priority=?,updated=?,revision=revision+1,title=?,body=?,
            reply_due=?,fix_due=?,status=?,replied=?,rating=?,escalation=?,paused_at=NULL,monitor_id=?
            WHERE ref=?""",
            (
                priority,
                at,
                f["title"],
                f["evidence"],
                at + rt if closed else min(at + rt, prior["reply_due"] + paused),
                at + ft if closed else min(at + ft, prior["fix_due"] + paused),
                "Open" if closed else prior["status"],
                None if closed else prior["replied"],
                None if closed else prior["rating"],
                0 if closed else prior["escalation"],
                cid,
                ref,
            ),
        )
        if closed:
            log(
                db,
                ref,
                at,
                "Monitor",
                "Reopened",
                "The monitored condition worsened after resolution.",
            )
        if not same:
            db.execute(
                "INSERT INTO monitor_links VALUES(?,?,?)", (cid, ref, prior["root_cid"])
            )
            log(
                db,
                ref,
                at,
                "Monitor",
                "Condition returned",
                "The device signal returned. The same ticket remains active. "
                + f["evidence"],
            )
        if priority < prior["priority"]:
            log(
                db,
                ref,
                at,
                "Monitor",
                "Priority raised",
                "The device signal has become more urgent. IT review requested.",
            )
        return prior["root_cid"], "updated" if same else "returned"
    cat = {
        "search": "search",
        "load": "performance",
        "space": "performance",
        "storage": "hardware",
        "crash": "app",
        "power": "hardware",
        "untrusted": "security",
    }.get(key, "general")
    ref = allocate(
        db,
        OWNER,
        at,
        "monitor",
        "incident",
        cat,
        f["title"],
        f["evidence"],
        "observed",
        f["team"],
        r["priority"],
        "monitor:" + cid,
        monitor=cid,
    )
    db.execute("INSERT INTO monitor_links VALUES(?,?,?)", (cid, ref, cid))
    log(
        db,
        ref,
        at,
        "Monitor",
        "Automatic referral",
        "The monitor requested a review. IT can inspect the device incident. No response is required to start the investigation.",
    )
    if r.get("followup"):
        log(db, ref, at, "Monitor", "Suggested IT check", r["followup"], True)
    log(
        db,
        ref,
        at,
        "Monitor",
        "Reason for referral",
        r.get("gate", "Operator review required."),
        True,
    )
    return cid, "opened"


def find(db, ref, owner=None):
    row = db.execute("SELECT * FROM requests WHERE ref=?", (ref,)).fetchone()
    if not row or (owner is not None and row["owner"] != owner):
        raise KeyError("Not found")
    return dict(row)


def past(db, actor, nonce):
    old = db.execute(
        "SELECT ref FROM receipts WHERE principal=? AND nonce=?", (actor, nonce)
    ).fetchone()
    return old[0] if old else None


def record(db, actor, nonce, ref):
    db.execute("INSERT INTO receipts VALUES(?,?,?)", (actor, nonce, ref))


def summary(r, t):
    r = dict(r)
    r["sla"] = (
        "Complete"
        if r["status"] not in ACTIVE
        else "Paused · condition cleared"
        if r["paused_at"] is not None
        else "Resolution overdue"
        if t >= r["fix_due"]
        else "Response overdue"
        if r["replied"] is None and t >= r["reply_due"]
        else "Acknowledged"
        if r["replied"] is not None
        else "Awaiting response"
    )
    return r


def describe(store, owner, ref, t):
    with store.db() as db:
        r = find(db, ref, owner)
        r = summary(r, t)
        r.pop("signature")
        r["snapshot"] = json.loads(r["snapshot"]) if r["snapshot"] else None
        r["history"] = [
            dict(x)
            for x in db.execute(
                """SELECT seq,at,actor,event,body,internal
            FROM updates WHERE ref=? AND (internal=0 OR ?) ORDER BY seq""",
                (ref, owner is None),
            )
        ]
        # A response is an external receipt only after a matching acknowledgement.
        row = db.execute(
            """SELECT receipt,attempts FROM outbox WHERE case_id=? ORDER BY rowid DESC LIMIT 1""",
            (r["monitor_id"] or ref,),
        ).fetchone()
        r["delivery"] = (
            (row["receipt"] or ("Delivery held" if row["attempts"] >= 5 else "Queued"))
            if row
            else "Local only"
        )
        if owner is not None:
            r.pop("owner")
            r.pop("monitor_id")
        return r


def listing(store, owner, t):
    args = (owner,) if owner is not None else ()
    where = "WHERE r.owner=?" if args else ""
    with store.db() as db:
        rows = db.execute(
            """SELECT r.ref,r.title,r.category,r.team,r.priority,r.opened,r.updated,r.status,r.origin,
            (SELECT count(1) FROM updates m WHERE m.ref=r.ref AND m.event='Reopened') AS reopens,
            r.kind,r.revision,r.paused_at,r.reply_due,r.fix_due,r.replied,r.assignee,r.escalation,r.approval,r.rating,
            COALESCE((SELECT max(seq) FROM updates u WHERE u.ref=r.ref AND u.internal=0 AND u.actor!='Employee'),0)
             > COALESCE((SELECT seq FROM seen s WHERE s.ref=r.ref AND s.owner=r.owner),0) AS unread
            FROM requests r """
            + where
            + """ ORDER BY
            CASE WHEN r.status IN ('Closed','Resolved') THEN 1 ELSE 0 END, r.escalation DESC,r.priority,
            r.updated DESC,r.rowid DESC""",
            args,
        ).fetchall()
    return [summary(row, t) for row in rows]


def read_mark(store, owner, ref, seq):
    with store.db() as db:
        find(db, ref, owner)
        if not db.execute(
            "SELECT 1 FROM updates WHERE ref=? AND internal=0 AND seq=?", (ref, seq)
        ).fetchone():
            raise ValueError("Invalid message.")
        db.execute(
            """INSERT INTO seen(owner,ref,seq) VALUES(?,?,?)
                      ON CONFLICT(owner,ref) DO UPDATE SET seq=max(seq,excluded.seq)""",
            (owner, ref, seq),
        )


def device(store, owner, t):
    if owner != OWNER:
        return None
    row = store.rows(
        "SELECT payload FROM observations WHERE dev=? ORDER BY t DESC LIMIT 1",
        store.get("alias"),
    )
    if not row:
        return None
    s = json.loads(row[0]["payload"])
    return {
        **{k: s.get(k) for k in ("t", "cpu", "ram", "free", "service")},
        "partial": bool(s.get("partial") or any(x is None for x in s.values())),
        "stale": not 0 <= t - s["t"] <= 300,
    }


def create(store, owner, p, t, dispatch=False):
    text = clean(p.description, 4)
    if p.external and not dispatch:
        raise ValueError("No approved request gateway is enabled.")
    kind = p.kind
    if kind == "service":
        if p.service not in SERVICES:
            raise ValueError("Select the service requested.")
        cat = p.service
    else:
        cat = classify(text)
        if p.service:
            raise ValueError("Only a service request can select a service.")
    # A reported security concern must reach the incident queue even from the catalog.
    if kind == "service" and classify(text) == "security":
        kind, cat = "incident", "security"
    if kind == "callback" and p.impact == "minor":
        impact = "limited"
    else:
        impact = p.impact
    priority = (
        "P2"
        if cat == "security" or impact == "blocked"
        else ("P4" if kind == "service" or impact == "minor" else "P3")
    )
    team = (
        ARTICLES[cat][0] if kind != "callback" or cat == "security" else "Service desk"
    )
    title = (
        SERVICES[cat]
        if kind == "service"
        else ("Callback requested" if kind == "callback" else ARTICLES[cat][1])
    )
    if kind == "callback":
        title += " · " + p.window
    # Separate different resources (such as A+B and A/B) and callback windows.
    normalized = re.sub(r"\s+", " ", text.casefold()).rstrip(".!? ") or text
    signature = kind + ":" + cat + ":" + normalized
    if kind == "callback":
        signature += ":" + p.window
    actor = "employee:" + owner
    with store.db() as db:
        db.execute("BEGIN IMMEDIATE")
        old = past(db, actor, p.nonce)
        if old:
            return {"ref": old, "duplicate": True}
        match = db.execute(
            """SELECT ref,priority FROM requests WHERE owner=? AND signature=?
          AND status IN ('Open','In progress','Waiting')""",
            (owner, signature),
        ).fetchone()
        if match:
            # Never bury a later work stoppage under a less urgent open report.
            if priority < match["priority"]:
                reply, fix = TARGETS[priority]
                db.execute(
                    """UPDATE requests SET priority=?,impact=?,revision=revision+1,
                            updated=?,reply_due=min(reply_due,?),fix_due=min(fix_due,?) WHERE ref=?""",
                    (priority, impact, t, t + reply, t + fix, match["ref"]),
                )
                log(
                    db,
                    match["ref"],
                    t,
                    "Employee",
                    "Priority raised",
                    "The same issue was reported with higher impact. Priority "
                    + priority
                    + ".",
                )
            record(db, actor, p.nonce, match[0])
            return {"ref": match[0], "duplicate": True}
        sample = device(store, owner, t) if p.attach else None
        if p.attach and (not sample or sample["stale"]):
            raise ValueError(
                "There is no fresh reading to attach. Clear the attachment or wait for a new reading."
            )
        ref = allocate(
            db,
            owner,
            t,
            p.origin,
            kind,
            cat,
            title,
            text,
            impact,
            team,
            priority,
            signature,
            snapshot=sample,
            external=p.external,
        )
        if p.external:
            # Only the explicitly consented initial dispatch. Internal notes cannot enter the envelope.
            key = ref + "-opened"
            payload = {
                "schema": 3,
                "mode": "support",
                "incident_key": ref,
                "event_id": key,
                "case": {
                    "requester_alias": owner,
                    "title": title,
                    "description": text,
                    "priority": priority,
                    "team": team,
                    "kind": kind,
                    "category": cat,
                    "impact": impact,
                    "opened": t,
                },
                "observed": sample,
            }
            db.execute(
                "INSERT INTO outbox(event_id,case_id,mode,payload) VALUES(?,?,'support',?)",
                (key, ref, json.dumps(payload)),
            )
        record(db, actor, p.nonce, ref)
    return {"ref": ref, "duplicate": False}


def change(store, owner, ref, p, t):
    staff = owner is None
    actor = "IT" if staff else "employee:" + owner
    text = clean(p.text) if p.text.strip() else ""
    with store.db() as db:
        db.execute("BEGIN IMMEDIATE")
        r = find(db, ref, owner)
        old = past(db, actor, p.nonce)
        if old:
            if old != ref:
                raise ValueError("Request ID already used.")
            return
        if p.revision != r["revision"]:
            raise ValueError(
                "This ticket changed. Refresh to read the newest response before updating."
            )
        status = r["status"]
        action = p.action
        if action not in (
            {
                "assign",
                "note",
                "reply",
                "wait",
                "resolve",
                "escalate",
                "approve",
                "deny",
            }
            if staff
            else {"comment", "confirm", "reopen", "rate"}
        ):
            raise PermissionError("Wrong role")
        if (
            action
            in (
                "reply",
                "note",
                "comment",
                "wait",
                "resolve",
                "deny",
                "reopen",
                "approve",
            )
            and not text
        ):
            raise ValueError("Include a short message for this update.")
        if action not in ("confirm", "reopen", "rate") and status not in ACTIVE:
            raise ValueError("Reopen the ticket before making more changes.")
        if r["paused_at"] is not None and action in (
            "escalate",
            "comment",
            "reopen",
            "resolve",
        ):
            elapsed = max(0, t - r["paused_at"])
            r["reply_due"] += elapsed
            r["fix_due"] += elapsed
            r["paused_at"] = None
            if action in ("escalate", "comment"):
                log(db, ref, t, "System", "SLA resumed", "A follow-up requires review.")
        if action == "assign":
            if p.team not in TEAMS:
                raise ValueError("Select a known support team.")
            r.update(team=p.team, assignee="IT operator", status="In progress")
            text = "An IT operator took ownership for " + p.team + "."
        elif action == "note":
            pass
        elif action in ("wait", "reply"):
            r["status"] = "Waiting" if action == "wait" else "In progress"
        elif action == "comment":
            if status == "Waiting":
                r["status"] = "In progress"
        elif action == "escalate":
            if r["escalation"] >= 2:
                raise ValueError("The service lead is already alerted.")
            r.update(
                escalation=2,
                team="Service lead",
                assignee="",
                priority="P2",
                reply_due=min(t + 900, r["reply_due"]),
                fix_due=min(t + 7200, r["fix_due"]),
            )
            text = text or "Sent to the local service lead queue for review."
        elif action in ("approve", "deny"):
            if r["kind"] != "service" or r["approval"] != "Pending":
                raise ValueError("No decision is pending.")
            r["approval"] = "Approved" if action == "approve" else "Denied"
            r["status"] = "In progress" if action == "approve" else "Resolved"
            text = (
                "Reviewed for fulfilment. No permissions or software were changed. "
                if action == "approve"
                else "Request declined. "
            ) + text
        elif action == "resolve":
            if r["approval"] == "Pending":
                raise ValueError(
                    "Record a service decision before proposing resolution."
                )
            r["status"] = "Resolved"
        elif action == "confirm":
            if status != "Resolved":
                raise ValueError("Only a proposed resolution can be confirmed.")
            r["status"] = "Closed"
            text = "The employee confirmed the resolution."
        elif action == "reopen":
            if status not in ("Resolved", "Closed"):
                raise ValueError("The ticket is already active.")
            if db.execute(
                "SELECT 1 FROM requests WHERE owner=? AND signature=? AND status IN ('Open','Waiting','In progress')",
                (owner, r["signature"]),
            ).fetchone():
                raise ValueError(
                    "A newer ticket for this issue is active. Add your update there."
                )
            reply, fix = TARGETS[r["priority"]]
            r.update(
                status="Open",
                replied=None,
                escalation=0,
                rating=None,
                reply_due=t + reply,
                fix_due=t + fix,
            )
            if r["kind"] == "service":
                r["approval"] = "Pending"
        elif action == "rate":
            if status != "Closed" or not p.rating or r["rating"] is not None:
                raise ValueError("Rate a closed ticket once.")
            r["rating"] = p.rating
            text = f"Employee rating {p.rating}/5. " + text
        if (
            action in ("wait", "reply", "approve", "deny", "resolve")
            and not r["replied"]
        ):
            r["replied"] = t
        r.update(updated=t)
        db.execute(
            """UPDATE requests SET updated=:updated,status=:status,
            team=:team,priority=:priority,assignee=:assignee,approval=:approval,replied=:replied,
            rating=:rating,escalation=:escalation,paused_at=:paused_at,reply_due=:reply_due,fix_due=:fix_due,
            revision=revision+1 WHERE ref=:ref""",
            r,
        )
        event = {
            "wait": "Needs information",
            "note": "Internal note",
            "assign": "Assigned",
            "resolve": "Resolution proposed",
            "approve": "Service approved",
            "deny": "Service denied",
            "confirm": "Confirmed",
            "rate": "Feedback",
            "reopen": "Reopened",
            "escalate": "Escalated",
            "reply": "Reply",
            "comment": "Update",
        }[action]
        log(db, ref, t, "IT" if staff else "Employee", event, text, action == "note")
        record(db, actor, p.nonce, ref)


def sweep(store, t):
    """Independent deadline escalation. Never performs a device action or publishes employee text."""
    with store.db() as db:
        db.execute("BEGIN IMMEDIATE")
        rows = db.execute(
            """SELECT * FROM requests WHERE paused_at IS NULL AND status IN ('Open','Waiting','In progress')
            AND ((escalation<2 AND fix_due<=?) OR (escalation=0 AND replied IS NULL AND reply_due<=?))""",
            (t, t),
        ).fetchall()
        for r in rows:
            level = 2 if r["fix_due"] <= t else 1
            db.execute(
                """UPDATE requests SET team='Service lead',assignee='',escalation=?,updated=?,revision=revision+1
             WHERE ref=?""",
                (level, t, r["ref"]),
            )
            log(
                db,
                r["ref"],
                t,
                "System",
                "SLA escalation",
                ("Resolution" if level == 2 else "First response")
                + " target missed. The service lead queue has been alerted locally.",
            )
        return len(rows)
