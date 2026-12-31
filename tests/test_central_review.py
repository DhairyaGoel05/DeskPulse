"""An actual loopback fleet server, durable endpoint graph and a simulated Windows service."""

from contextlib import closing
import secrets
import socket
import threading
import time
from unittest.mock import Mock

import httpx
import pytest
import uvicorn
from fastapi import HTTPException

from fleet_validation import isolated
from pulse import telemetry, windows, workflow, hub, fleet_policy
from pulse.fleet_policy import Decision
from pulse.hub import Report
from pulse.store import now, token
from pulse.uplink import Publisher, Sender
from pulse.workflow import Operations


@pytest.fixture
def central(tmp_path):
    with isolated() as db, socket.socket() as sock:
        key = secrets.token_hex(32)
        device = "PC-201"
        token = db.enroll(device)
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        server = uvicorn.Server(
            uvicorn.Config(
                hub.app_for(db, key),
                host="127.0.0.1",
                port=port,
                access_log=False,
                log_level="error",
            )
        )
        thread = threading.Thread(
            target=server.run, kwargs={"sockets": [sock]}, daemon=True
        )
        thread.start()
        try:
            for _ in range(200):
                if server.started:
                    break
                time.sleep(0.05)
            assert server.started
            url = f"http://127.0.0.1:{port}"
            with httpx.Client(
                base_url=url,
                trust_env=False,
                headers={"Authorization": "Bearer " + key},
            ) as client:
                yield db, client, Sender(url, device, token)
        finally:
            server.should_exit = True
            thread.join(timeout=10)


@pytest.mark.parametrize(
    "outcome", ["approve", "reject", "freeze", "revoked", "changed", "expire", "late"]
)
def test_review_roundtrip(central, tmp_path, monkeypatch, outcome):
    db, client, sender = central
    # Move only this application's clock. Keep network waits and database clocks in real time.
    at = now()
    monkeypatch.setattr(workflow, "now", lambda: at)
    monkeypatch.setattr(hub, "time", Mock(time=lambda: at))
    start = Mock(return_value="Start requested")
    verify = Mock(return_value=True)
    monkeypatch.setattr(windows, "search_permission", lambda: None)
    monkeypatch.setattr(windows.SearchStart, "start", start)
    monkeypatch.setattr(windows.SearchStart, "verify", verify)
    with closing(Operations(tmp_path)) as ops:
        ops.allow_search = True
        pub = Publisher(ops.store, sender, ops.central_decision)
        ops.publisher = pub
        dev = ops.store.get("alias")

        def feed(scene="approval"):
            data, h = telemetry.synth(scene, at)
            monkeypatch.setattr(telemetry, "capture", lambda: (data[-1], h))
            ids = ops.window(dev, "live", "windows", data, h)["cases"]
            pub.enqueue(data[-1])
            assert pub.drain()
            return ids

        cid = feed()[0]
        case = ops.store.case(cid)
        assert case["expires"] == at + 900 and case["status"] == "approval"
        with pytest.raises(ValueError):
            ops.decide(cid, case["nonce"], "approve")

        def pending():
            return client.get("/v1/overview").json()["reviews"]

        request = pending()[0]
        data = dict(
            action="start_search",
            device=sender.device,
            episode=cid,
            request_id=request["request_id"],
            expires=request["expires"],
            decision="reject" if outcome == "reject" else "approve",
        )
        assert request["request_id"] != case["nonce"]
        assert (
            client.post(
                "/v1/decision",
                json=data,
                headers={"Authorization": "Bearer " + sender.token},
            ).status_code
            == 403
        )
        assert (
            client.post("/v1/decision", json=data | {"action": "install"}).status_code
            == 422
        )
        assert (
            client.post("/v1/decision", json=data | {"request_id": token()}).status_code
            == 409
        )
        if outcome == "revoked":
            db.revoke(sender.device)
            assert client.post("/v1/decision", json=data).status_code == 409
            assert not pending()
            start.assert_not_called()
            return
        if outcome == "expire":
            at += 901
            assert client.post("/v1/decision", json=data).status_code == 409
            ops.reconcile(startup=False)
            assert ops.store.case(cid)["status"] == "review"
            start.assert_not_called()
            return
        if outcome == "late":
            for _ in range(7):
                at += 60
                assert feed() == [cid]
            assert pending()[0]["expires"] == request["expires"]
        assert client.post("/v1/decision", json=data).status_code == 200
        assert client.post("/v1/decision", json=data).status_code == 409
        with pytest.raises(ValueError):
            ops.central_decision(Decision(**(data | {"device": "PC-202"})))
        if outcome == "freeze":
            ops.store.set("freeze", "1")
        at += 60
        feed("healthy" if outcome == "changed" else "approval")
        good = outcome in ("approve", "late")
        assert ops.store.case(cid)["status"] == ("recovered" if good else "review")
        assert start.call_count == int(good) and verify.call_count == int(good) * 2
        with pytest.raises(ValueError):
            ops.central_decision(Decision(**data))
        if good:
            at += 60
            feed("healthy")
            assert not pending() and not db.view(at)["active"]
        assert start.call_count == int(good)
        assert len(ops.store.rows("SELECT * FROM claims")) == int(good)
        assert any(
            "IT " in e["event"] for e in db.view(at, device=sender.device)["events"]
        )


def test_group_scope_paging_and_return(tmp_path):
    with isolated() as db:
        t = now()
        keys = {}

        def send(i, labels, at, seq=1):
            dev = f"PC-{i:05}"
            if dev not in keys:
                keys[dev] = db.enroll(dev)
            payload = Report(
                device=dev,
                seq=seq,
                observed=at,
                cpu=54,
                ram=50,
                free=60,
                partial=False,
                alerts=[]
                if labels is None
                else [
                    dict(
                        episode=f"DP-{i:014X}",
                        family="crash",
                        severity="P3",
                        components=labels,
                    )
                ],
            )
            db.push(payload, keys[dev], t)

        for i in range(51):
            send(i, ["Excel.exe" if i % 2 else "EXCEL.EXE"], t - 60)
        for i, labels in enumerate(
            [[], [], ["Excel.exe", "Editor.exe"], ["Editor.exe"]], start=51
        ):
            send(i, labels, t - 30)
        send(55, ["EXCEL.exe"], t - 4000)
        v = db.view(t)
        assert v["active"] == 56 and v["queue_count"] == 6
        parent = next(row["parent"] for row in v["rows"] if row["members"] == 51)
        assert len(db.view(t, parent=parent)["rows"]) == 50
        assert len(db.view(t, parent=parent, offset=50)["rows"]) == 1
        send(0, None, t, 2)
        assert not db.view(t, parent=parent)["more"]
        db.revoke("PC-00001")
        assert db.view(t)["active"] == 54
        with pytest.raises(HTTPException):
            fleet_policy.decide(
                db,
                Decision(
                    device="PC-00002",
                    decision="approve",
                    request_id=token(),
                    action="start_search",
                    episode="DP-00000000000002",
                    expires=t + 60,
                ),
                t,
            )
