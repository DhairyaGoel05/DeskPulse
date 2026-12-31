"""Race eight identical operator requests and PC retries against a disposable hub."""

import secrets
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from fastapi.testclient import TestClient

from pulse import hub
from pulse.store import token
from fleet_validation import isolated


def race(op):
    n = 8
    rendezvous = Barrier(n)

    def one(i):
        rendezvous.wait(timeout=20)
        return op()

    with ThreadPoolExecutor(max_workers=n) as pool:
        results = list(pool.map(one, range(n)))
    return results


def exactly_once(results):
    codes = sorted(r.status_code for r in results)
    assert codes == [200] + [409] * 7, codes
    return next(r for r in results if r.status_code == 200).json()


def auth(k):
    return {"Authorization": "Bearer " + k}


def test_concurrent_acknowledgement_closure_and_decision_delivery():
    with isolated() as db:
        operator = secrets.token_hex(32)
        with TestClient(hub.app_for(db, operator), headers=auth(operator)) as c:
            t = int(time.time())
            # 24 open crash cases (one with a quiet ticket) and one separate Search review.
            for i in range(25):
                device = f"PC-{i:04d}"
                k = db.enroll(device)
                data = dict(
                    device=device,
                    partial=False,
                    seq=1,
                    observed=t,
                    cpu=15,
                    ram=41,
                    free=32,
                )
                episode = f"DP-{i:014x}".upper()
                alert = dict(
                    episode=episode,
                    family="crash",
                    severity="P3",
                    components=["Editor.exe"],
                )
                if i == 24:
                    data["review"] = dict(
                        action="start_search",
                        episode=episode,
                        request_id=token(),
                        expires=t + 650,
                    )
                    alert.update(family="search", components=[])
                if i == 23:
                    data["tickets"] = [
                        dict(
                            family="crash",
                            episode=episode,
                            ref="INC-123456789A",
                            revision=3,
                            last_event=t - 1400,
                        )
                    ]
                data["alerts"] = [alert]
                assert (
                    c.post("/v1/reports", json=data, headers=auth(k)).status_code == 200
                )
            v = c.get("/v1/overview").json()
            group = next(r for r in v["rows"] if r["members"] == 24)
            batch = dict(
                confirmed=True, snapshot=group["snapshot"], parent=group["parent"]
            )
            ack = race(lambda: c.post("/v1/groups/ack", json=batch))
            assert exactly_once(ack) == {"acknowledged": 24}
            with db.tx() as q:
                rows = q(
                    "SELECT device,COUNT(*) AS n FROM fleet_events WHERE event LIKE ? GROUP BY device",
                    ("Acknowledged via %",),
                ).fetchall()
                assert len(rows) == 24 and all(r["n"] == 1 for r in rows)
            offered = v["tickets"][0]
            closing = {
                a: offered[a]
                for a in (
                    "device",
                    "episode",
                    "ref",
                    "family",
                    "last_event",
                    "revision",
                )
            }
            assert exactly_once(
                race(
                    lambda: c.post(
                        "/v1/tickets/close", json=dict(closing, confirmed=True)
                    )
                )
            ) == {"queued": True}
            approve = dict(data["review"], device=data["device"], decision="approve")
            assert exactly_once(race(lambda: c.post("/v1/decision", json=approve))) == {
                "saved": True
            }
            # Duplicate HTTP responses must never carry a second vote.
            resend = dict(data, seq=2)
            result = race(lambda: c.post("/v1/reports", headers=auth(k), json=resend))
            assert sum(r.json().get("decision") == approve for r in result) == 1
            assert sum(r.json().get("result") == "accepted" for r in result) == 1
