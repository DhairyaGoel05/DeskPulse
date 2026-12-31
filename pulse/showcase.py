"""Isolated two-role walkthrough. Synthetic observations and a disposable local database."""

from dataclasses import asdict
from . import support, telemetry
from .portal import Ticket
from .store import now, token


def seed(ops):
    store = ops.store
    if ops.gateway or ops.advisor.enabled or ops.allow_search or ops.allow_index:
        raise ValueError(
            "The walkthrough cannot have action grants or remote integrations."
        )
    if store.recent() or support.listing(store, None, now()):
        raise ValueError("Start with an empty temporary workspace.")
    store.showcase = True
    store.set("alias", "LAB-PREVIEW")
    t = now()
    for age, fields in [
        (
            1520,
            dict(
                impact="blocked",
                description="I am connected to the VPN but the internal site times out.",
            ),
        ),
        (
            540,
            dict(
                origin="catalog",
                kind="service",
                service="access",
                description="Need read access to the project folder to review the launch plan.",
            ),
        ),
        (
            180,
            dict(
                origin="contact",
                kind="callback",
                window="Afternoon",
                description="My laptop has a damaged display. Please coordinate a replacement.",
            ),
        ),
    ]:
        support.create(store, support.OWNER, Ticket(nonce=token(), **fields), t - age)
    support.sweep(store, t)
    disk(ops, critical=False)


def disk(ops, critical=True):
    if not ops.store.showcase or ops.store.get("alias") != "LAB-PREVIEW":
        raise PermissionError()
    with ops.lock:
        scene = "critical" if critical else "forecast"
        rows, health = telemetry.synth(scene, now())
        if critical:
            with ops.store.db() as db:
                # Replace a single synthetic sample even if both steps ran in the same second.
                db.execute(
                    "DELETE FROM observations WHERE dev=? AND t=?",
                    ("LAB-PREVIEW", rows[-1].t),
                )
        ops.store.record("LAB-PREVIEW", asdict(rows[-1]))
        return ops.window("LAB-PREVIEW", "demo", scene, rows, health)
