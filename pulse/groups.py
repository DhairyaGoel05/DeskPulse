"""Application-level crash groups. A case has one revision even with several memberships."""

import hashlib
import secrets

from fastapi import HTTPException
from pydantic import Field

from .fleet_policy import Model, WAVE

SCHEMA = """
CREATE TABLE IF NOT EXISTS fleet_windows(
 signature TEXT NOT NULL, anchor BIGINT NOT NULL, parent TEXT NOT NULL UNIQUE,
 PRIMARY KEY(signature,anchor));
CREATE TABLE IF NOT EXISTS fleet_apps(
 device TEXT NOT NULL, episode TEXT NOT NULL, signature TEXT NOT NULL,
 label TEXT NOT NULL, parent TEXT NOT NULL, PRIMARY KEY(device,signature));
CREATE INDEX IF NOT EXISTS fleet_apps_parent ON fleet_apps(parent,device);
CREATE TABLE IF NOT EXISTS fleet_upgrades(name TEXT PRIMARY KEY);
"""


class GroupAck(Model):
    parent: str = Field(pattern=r"^GRP-[0-9A-F]{14}$")
    snapshot: str = Field(pattern=r"^[0-9a-f]{64}$")
    confirmed: bool


def bootstrap(q):
    """Migrate existing memberships just once and keep the v4.1 tables intact."""
    if not q(
        "INSERT INTO fleet_upgrades VALUES('app-memberships') ON CONFLICT DO NOTHING"
    ).rowcount:
        return
    q("INSERT INTO fleet_windows SELECT signature,anchor,parent FROM fleet_waves")
    rows = q("""SELECT c.device,c.episode,c.component,c.opened,m.parent
        FROM fleet_cases c LEFT JOIN fleet_members m ON m.device=c.device AND m.episode=c.episode
        WHERE c.family='crash' AND c.state!='Cleared' AND c.component<>''
        ORDER BY c.opened,c.device""").fetchall()
    for r in rows:
        labels = r["component"].split(", ")
        if r["parent"] and len(labels) == 1:
            q(
                "INSERT INTO fleet_apps VALUES(?,?,?,?,?)",
                (r["device"], r["episode"], labels[0].lower(), labels[0], r["parent"]),
            )
        else:
            assign(q, r["device"], r["episode"], labels, r["opened"])


def bucket(q, signature, observed):
    # A guarded upsert serializes writers for a given executable in both databases.
    # Older windows are separate rows. Only a later onset can advance the live anchor.
    head = q(
        """INSERT INTO fleet_waves VALUES(?,?,?)
        ON CONFLICT(signature) DO UPDATE SET
        parent=CASE WHEN excluded.anchor-fleet_waves.anchor>? THEN excluded.parent ELSE fleet_waves.parent END,
        anchor=CASE WHEN excluded.anchor-fleet_waves.anchor>? THEN excluded.anchor ELSE fleet_waves.anchor END
        RETURNING parent,anchor""",
        (signature, observed, "GRP-" + secrets.token_hex(7).upper(), WAVE, WAVE),
    ).fetchone()
    if abs(observed - head["anchor"]) <= WAVE:
        q(
            "INSERT INTO fleet_windows VALUES(?,?,?) ON CONFLICT DO NOTHING",
            (signature, head["anchor"], head["parent"]),
        )
        return head["parent"]
    past = q(
        """SELECT parent FROM fleet_windows WHERE signature=? AND anchor BETWEEN ? AND ?
        ORDER BY ABS(anchor-?),anchor LIMIT 1""",
        (signature, observed - WAVE, observed + WAVE, observed),
    ).fetchone()
    if past:
        return past["parent"]
    parent = "GRP-" + secrets.token_hex(7).upper()
    q("INSERT INTO fleet_windows VALUES(?,?,?)", (signature, observed, parent))
    return parent


def assign(q, device, episode, components, observed):
    old = {
        r["signature"]: r["parent"]
        for r in q(
            "SELECT signature,parent FROM fleet_apps WHERE device=? AND episode=?",
            (device, episode),
        )
    }
    q("DELETE FROM fleet_apps WHERE device=?", (device,))
    for sig, label in sorted({x.lower(): x for x in components}.items()):
        parent = old.get(sig) or bucket(q, sig, observed)
        q(
            "INSERT INTO fleet_apps VALUES(?,?,?,?,?)",
            (device, episode, sig, label, parent),
        )


def source(by_app):
    # Older embedded callers request the unambiguous single-app projection.
    # The fleet dashboard and public API include every matching application.
    qualifier = "" if by_app else " AND c.component NOT LIKE '%%, %%'"
    return (
        """WITH incidents AS (
      SELECT c.device,c.family,c.severity,c.episode,c.opened,c.last_seen,c.state,c.revision,
          COALESCE(m.label,c.component) AS component,d.observed,d.partial,d.cpu,d.ram,d.free,
          COALESCE(m.parent,c.device || ':' || c.family) AS cluster,m.parent
      FROM fleet_cases c JOIN fleet_devices d ON d.device=c.device
      LEFT JOIN fleet_apps m ON c.family='crash' AND m.device=c.device AND m.episode=c.episode
      """
        + qualifier
        + """
      WHERE c.state!='Cleared' AND d.revoked=0
    ) """
    )


QUEUE = """SELECT MIN(device) AS device, MIN(family) AS family, MIN(severity) AS severity,
      MIN(component) AS component, MAX(state) AS state, MAX(observed) AS observed,
      MIN(revision) AS revision, MIN(parent) AS parent, COUNT(*) AS members,
      COUNT(CASE WHEN state='Open' THEN 1 END) AS open_members
    FROM incidents GROUP BY cluster ORDER BY MIN(severity),MAX(state) DESC,cluster
    LIMIT 51 OFFSET ?"""


def opened(q, parent, lock=False):
    return q(
        """SELECT c.device,c.episode,c.revision FROM fleet_cases c JOIN fleet_apps m
         ON c.device=m.device AND c.episode=m.episode JOIN fleet_devices d ON c.device=d.device
         WHERE m.parent=? AND c.family='crash' AND c.state='Open' AND d.revoked=0
         ORDER BY c.device"""
        + (" FOR UPDATE OF d,c" if lock else ""),
        (parent,),
    ).fetchall()


def fingerprint(rows):
    h = hashlib.sha256()
    for r in rows:
        h.update(f"{r['device']}:{r['episode']}:{r['revision']}\n".encode())
    return h.hexdigest()


def acknowledge(db, op, at):
    if not op.confirmed:
        raise HTTPException(409, "Confirm the affected group before acknowledging it.")
    with db.tx(True) as q:
        rows = opened(q, op.parent, db.pool is not None)
        if not rows or fingerprint(rows) != op.snapshot:
            raise HTTPException(409, "The group changed. Refresh and confirm again.")
        for r in rows:
            changed = q(
                """UPDATE fleet_cases SET state='Acknowledged',revision=revision+1
                  WHERE device=? AND family='crash' AND episode=? AND revision=? AND state='Open'""",
                (r["device"], r["episode"], r["revision"]),
            )
            if changed.rowcount != 1:
                raise HTTPException(409, "The group changed.")
            q(
                "INSERT INTO fleet_events VALUES(?,?,?,?,?,?)",
                (
                    r["device"],
                    "crash",
                    r["revision"] + 1,
                    at,
                    "Acknowledged via " + op.parent,
                    r["episode"],
                ),
            )
    return len(rows)
