"""Server-side grouping and one-shot decisions for existing WSearch requests only."""

import json
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

ID = r"^[A-Za-z0-9][A-Za-z0-9_-]{2,47}$"
REVIEW_WINDOW = 900
FRESH = 125
WAVE = 1800
SCHEMA = """
CREATE TABLE IF NOT EXISTS fleet_waves(
 signature TEXT PRIMARY KEY, anchor BIGINT NOT NULL,parent TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS fleet_members(
 device TEXT PRIMARY KEY,parent TEXT NOT NULL,episode TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS fleet_parent ON fleet_members(parent);
CREATE TABLE IF NOT EXISTS fleet_reviews(
 device TEXT NOT NULL REFERENCES fleet_devices(device),episode TEXT NOT NULL,
 request_id TEXT NOT NULL UNIQUE,expires BIGINT NOT NULL,requested BIGINT NOT NULL,
 choice TEXT,decided BIGINT,ended BIGINT,PRIMARY KEY(device,episode));
CREATE INDEX IF NOT EXISTS open_reviews ON fleet_reviews(ended,expires);
CREATE TABLE IF NOT EXISTS fleet_deliveries(
 request_id TEXT PRIMARY KEY REFERENCES fleet_reviews(request_id),
 seq BIGINT NOT NULL,attempt TEXT NOT NULL,offered BIGINT NOT NULL,confirmed BIGINT);
"""


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class Review(Model):
    action: Literal["start_search"]
    episode: str = Field(pattern=r"^DP-[0-9A-F]{14}$")
    request_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    expires: int = Field(gt=0, le=2**53 - 1)


class Decision(Review):
    device: str = Field(pattern=ID)
    decision: Literal["approve", "reject"]


def correlate(q, device, alert, observed):
    from .groups import assign

    assign(q, device, alert.episode, alert.components, observed)


def sync_review(q, report, now, previous=None):
    p = report.review
    device = report.device
    if not p or not now < p.expires <= now + REVIEW_WINDOW + 120:
        q(
            "UPDATE fleet_reviews SET ended=? WHERE device=? AND ended IS NULL",
            (now, device),
        )
        return
    if abs(now - report.observed) > FRESH:
        # A delayed matching observation hides a pending request via the freshness
        # filter. A vote that was never offered must still pass the original
        # freshness gate. A lost response can be retried only on fresh evidence.
        q(
            """UPDATE fleet_reviews SET ended=? WHERE device=? AND ended IS NULL AND
               (episode<>? OR request_id<>? OR expires<>? OR (choice IS NOT NULL AND NOT EXISTS
               (SELECT 1 FROM fleet_deliveries x WHERE x.request_id=fleet_reviews.request_id AND x.confirmed IS NULL)))""",
            (now, device, p.episode, p.request_id, p.expires),
        )
        return
    q(
        """UPDATE fleet_reviews SET ended=? WHERE device=? AND ended IS NULL AND choice IS NOT NULL AND decided<?
            AND NOT EXISTS (SELECT 1 FROM fleet_deliveries x WHERE x.request_id=fleet_reviews.request_id AND x.confirmed IS NULL)""",
        (now, device, now - FRESH),
    )
    q(
        """UPDATE fleet_reviews SET ended=? WHERE device=? AND ended IS NULL AND
          (episode<>? OR request_id<>? OR expires<>?)""",
        (now, device, p.episode, p.request_id, p.expires),
    )
    # v4.1 could mark a delayed, otherwise valid review as ended. Rescue
    # that exact request only. A withdrawal, partial report or vote stays final.
    if (
        previous
        and previous["payload"]
        and previous["received"] - previous["observed"] > FRESH
        and json.loads(previous["payload"]).get("review") == p.model_dump()
    ):
        q(
            """UPDATE fleet_reviews SET ended=NULL WHERE device=? AND episode=? AND request_id=?
              AND expires=? AND choice IS NULL AND decided IS NULL AND ended=? AND ended<expires""",
            (device, p.episode, p.request_id, p.expires, previous["received"]),
        )
    q(
        """INSERT INTO fleet_reviews(device,episode,request_id,expires,requested)
          VALUES(?,?,?,?,?) ON CONFLICT DO NOTHING""",
        (device, p.episode, p.request_id, p.expires, now),
    )


def decision_for(q, report, now, attempt=""):
    """Offer a single immutable decision. Only a device receipt completes delivery."""
    p = report.review
    if not p or report.partial or abs(now - report.observed) > FRESH:
        return None
    vote = q(
        """SELECT r.choice FROM fleet_reviews r
           JOIN fleet_devices d ON d.device=r.device
           LEFT JOIN fleet_deliveries x ON x.request_id=r.request_id
           WHERE r.device=? AND r.episode=? AND r.request_id=? AND r.expires=?
           AND r.expires>? AND r.ended IS NULL AND r.choice IS NOT NULL
           AND x.confirmed IS NULL AND (r.decided>=? OR x.request_id IS NOT NULL)
           AND d.seq=? AND d.revoked=0 AND d.partial=0 AND d.observed=?""",
        (
            report.device,
            p.episode,
            p.request_id,
            p.expires,
            now,
            now - FRESH,
            report.seq,
            report.observed,
        ),
    ).fetchone()
    if not vote:
        return None
    # Coalesce concurrent copies of one HTTP attempt. An authenticated retry can
    # use the same buffered sequence with a new transport ID. Neither field grants authority.
    update = q(
        """INSERT INTO fleet_deliveries(request_id,seq,attempt,offered) VALUES(?,?,?,?)
           ON CONFLICT(request_id) DO UPDATE SET seq=excluded.seq,attempt=excluded.attempt,offered=excluded.offered
           WHERE fleet_deliveries.confirmed IS NULL AND (fleet_deliveries.seq<excluded.seq
            OR (fleet_deliveries.seq=excluded.seq AND excluded.attempt<>'' AND fleet_deliveries.attempt<>excluded.attempt))""",
        (p.request_id, report.seq, attempt, now),
    )
    if update.rowcount:
        return Decision(
            **p.model_dump(), device=report.device, decision=vote["choice"]
        ).model_dump()
    return None


def confirm(q, receipt, now):
    """Caller has authenticated and locked this enrollment. Never accept an unsolicited receipt."""
    row = q(
        """SELECT x.confirmed, r.ended FROM fleet_deliveries x JOIN fleet_reviews r ON x.request_id=r.request_id
           WHERE r.request_id=? AND r.device=? AND r.episode=? AND r.expires=? AND r.choice=?""",
        (
            receipt.request_id,
            receipt.device,
            receipt.episode,
            receipt.expires,
            receipt.decision,
        ),
    ).fetchone()
    if not row:
        raise HTTPException(409, "No matching delivery.")
    if row["confirmed"] is not None:
        return
    if row["ended"] is not None or now >= receipt.expires:
        raise HTTPException(409, "Review no longer active.")
    q(
        "UPDATE fleet_deliveries SET confirmed=? WHERE request_id=?",
        (now, receipt.request_id),
    )
    q("UPDATE fleet_reviews SET ended=? WHERE request_id=?", (now, receipt.request_id))
    case = q(
        """UPDATE fleet_cases SET revision=revision+1 WHERE device=? AND family='search'
        AND episode=? RETURNING revision""",
        (receipt.device, receipt.episode),
    ).fetchone()
    if case:
        q(
            "INSERT INTO fleet_events VALUES(?,?,?,?,?,?)",
            (
                receipt.device,
                "search",
                case["revision"],
                now,
                "Device confirmed decision receipt",
                receipt.episode,
            ),
        )


def decide(db, op, at):
    with db.tx(True) as q:
        dev = q(
            "SELECT * FROM fleet_devices WHERE device=?"
            + (" FOR UPDATE" if db.pool else ""),
            (op.device,),
        ).fetchone()
        if (
            not dev
            or dev["revoked"]
            or dev["partial"]
            or abs(at - dev["observed"]) > FRESH
        ):
            raise HTTPException(409, "Device evidence is unavailable or stale.")
        r = q(
            """UPDATE fleet_reviews SET choice=?,decided=? WHERE device=? AND episode=?
            AND request_id=? AND expires=? AND expires>? AND choice IS NULL AND ended IS NULL""",
            (op.decision, at, op.device, op.episode, op.request_id, op.expires, at),
        )
        if not r.rowcount:
            raise HTTPException(409, "Review already decided, stale or unavailable.")
        case = q(
            """UPDATE fleet_cases SET revision=revision+1 WHERE device=? AND family='search'
          AND state!='Cleared' AND episode=? RETURNING revision""",
            (op.device, op.episode),
        ).fetchone()
        if not case:
            raise HTTPException(409, "The episode changed.")
        q(
            "INSERT INTO fleet_events VALUES(?,?,?,?,?,?)",
            (
                op.device,
                "search",
                case["revision"],
                at,
                "IT approved one WSearch attempt"
                if op.decision == "approve"
                else "IT rejected WSearch start",
                op.episode,
            ),
        )


def reviews(q, now, device, offset):
    rows = q(
        """SELECT v.device,v.episode,v.request_id,v.expires,v.choice,d.observed,d.cpu,d.ram,d.free
        FROM fleet_reviews v JOIN fleet_devices d ON d.device=v.device
        WHERE d.revoked=0 AND d.partial=0 AND v.ended IS NULL AND v.expires>? AND d.observed>=?
        AND (?='' OR v.device=?) ORDER BY v.expires,v.device LIMIT 51 OFFSET ?""",
        (now, now - FRESH, device, device, offset),
    ).fetchall()
    return dict(reviews=[dict(x) for x in rows[:50]], review_more=len(rows) > 50)
