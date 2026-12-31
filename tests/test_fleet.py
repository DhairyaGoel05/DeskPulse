"""Central service tests. Lifecycle, authorization, offline publishing, and real HTTP."""

from contextlib import closing
from dataclasses import replace
from concurrent.futures import ThreadPoolExecutor
import json
from unittest.mock import Mock

from fastapi.testclient import TestClient
import pytest
from pulse import telemetry
from pulse.hub import app_for, Database, STALE_SECONDS
from pulse.store import Store, now
from pulse.workflow import Operations
from pulse.uplink import Sender, Publisher
from fleet_validation import run


def auth(key):
    return {"Authorization": "Bearer " + key}


@pytest.fixture()
def env(tmp_path):
    db = Database(tmp_path / "central.db")
    operator = "fixture-" + "a" * 48
    with TestClient(app_for(db, operator)) as web:
        yield db, web, auth(operator), auth(db.enroll("PC-0001"))
    db.close()


def snapshot(seq=1, **extra):
    return (
        dict(
            device="PC-0001",
            seq=seq,
            observed=now(),
            cpu=35,
            ram=51,
            free=34,
            partial=False,
            alerts=[
                dict(
                    family="crash",
                    severity="P3",
                    episode="DP-00000000000011",
                    components=["editor.exe"],
                )
            ],
        )
        | extra
    )


def test_central_scope_idempotency_revocation(env):
    db, c, admin, endpoint = env
    post = "/v1/reports"
    p = snapshot()
    assert c.post(post, json=p).status_code == 401
    assert c.post(post, json=p, headers=admin).status_code == 403
    other = auth(db.enroll("PC-0002"))
    assert c.post(post, json=p, headers=other).status_code == 403
    assert c.get("/v1/overview", headers=endpoint).status_code == 403
    assert c.post(post, json=p, headers=endpoint).json()["result"] == "accepted"
    assert c.post(post, json=p, headers=endpoint).json()["result"] == "duplicate"
    assert c.post(post, json=p | {"ram": 10}, headers=endpoint).status_code == 409
    assert c.post(post, json=p | {"seq": 5}, headers=endpoint).status_code == 200
    assert c.post(post, json=p, headers=endpoint).status_code == 409
    overview = c.get("/v1/overview", headers=admin).json()
    assert (
        overview["enrolled"] == 2
        and overview["active"] == 1
        and overview["pending"] == 1
    )
    assert "digest" not in str(overview)
    db.revoke(p["device"])
    assert c.post(post, json=p | {"seq": 6}, headers=endpoint).status_code == 403


def test_ack_clear_return_and_history(env):
    db, c, admin, endpoint = env
    p = snapshot()

    def send(seq, **more):
        return c.post("/v1/reports", headers=endpoint, json=p | {"seq": seq} | more)

    def overview():
        return c.get("/v1/overview?device=PC-0001", headers=admin).json()

    assert send(1).status_code == 200
    cmd = {"device": "PC-0001", "family": "crash", "revision": 1}
    assert c.post("/v1/ack", headers=endpoint, json=cmd).status_code == 403
    assert c.post("/v1/ack", headers=admin, json=cmd).status_code == 200
    assert c.post("/v1/ack", headers=admin, json=cmd).status_code == 409
    assert send(2).status_code == 200
    assert overview()["rows"][0]["state"] == "Acknowledged"
    assert send(3, alerts=[], partial=True).status_code == 200
    assert overview()["active"] == 1
    assert send(4, alerts=[]).status_code == 200
    assert overview()["active"] == 0
    assert (
        send(
            5,
            alerts=[
                p["alerts"][0] | {"episode": "DP-00000000000012", "severity": "P2"}
            ],
        ).status_code
        == 200
    )
    assert overview()["urgent"] == 1 and len(overview()["events"]) == 4
    assert db.view(now() + STALE_SECONDS + 2, mode="stale")["overdue"] == 1


@pytest.mark.parametrize(
    "bad",
    [
        {"cpu": -1},
        {"free": None},
        {"command": "ignore"},
        {"observed": 1},
        {"observed": now() + 5000},
        {
            "alerts": [
                {"family": "bogus", "severity": "P2", "episode": "DP-00000000000000"}
            ]
        },
        {
            "alerts": [
                {
                    "family": "crash",
                    "severity": "P2",
                    "episode": "DP-00000000000000",
                    "components": [r"C:\folder\private.exe"],
                }
            ]
        },
    ],
)
def test_closed_reporting_schema(env, bad):
    db, c, _, endpoint = env
    r = c.post("/v1/reports", headers=endpoint, json=snapshot(**bad))
    assert r.status_code == 422 and "private.exe" not in r.text
    assert db.view(now())["pending"] == 1


def test_parallel_same_report(env):
    _, c, _, endpoint = env
    p = snapshot()
    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(
            pool.map(
                lambda _: c.post("/v1/reports", headers=endpoint, json=p).json()[
                    "result"
                ],
                range(12),
            )
        )
    assert results.count("accepted") == 1 and results.count("duplicate") == 11


@pytest.mark.parametrize(
    "url",
    [
        "http://example.invalid",
        "https://u:p@example.invalid",
        "https://example.invalid/a",
        "https://example.invalid/?key=a",
    ],
)
def test_sender_requires_origin_and_tls(url):
    with pytest.raises(ValueError):
        Sender(url, "PC-0001", "1" * 64)


def test_reconnect_survives_restart_and_only_sends_changes(tmp_path):
    store = Store(tmp_path)
    sender = Sender("http://127.0.0.1:8888", "PC-0001", "a" * 64)
    fake = Mock(side_effect=[TimeoutError(), None])
    sender.submit = fake
    pub = Publisher(store, sender)
    sample = telemetry.synth("healthy", now())[0][-1]
    assert pub.enqueue(sample)
    assert not pub.enqueue(replace(sample, t=sample.t + 60))
    with pytest.raises(TimeoutError):
        pub.drain()
    resumed = Publisher(Store(tmp_path), sender)
    assert resumed.drain() and not resumed.drain()
    assert fake.call_args_list[0] == fake.call_args_list[1]
    assert resumed.enqueue(replace(sample, t=sample.t + 900))
    assert resumed.enqueue(replace(sample, t=sample.t + 960, partial=("System",)))
    assert "a" * 64 not in str(store.rows("select * from fleet_buffer"))


def test_scan_publishes_active_and_quiet_snapshot(tmp_path, monkeypatch):
    with closing(Operations(tmp_path)) as ops:
        src = Sender("http://127.0.0.1:8888", "PC-0001", "a" * 64)
        ops.publisher = Publisher(ops.store, src)
        initial = now() - 240
        for i, scene in enumerate(["healthy", "critical", "healthy", "healthy"]):
            rows, h = telemetry.synth(scene, initial + i * 60)
            monkeypatch.setattr(telemetry, "capture", lambda: (rows[-1], h))
            ops.scan()
        payloads = [
            json.loads(row["body"])
            for row in ops.store.rows("select * from fleet_buffer order by seq")
        ]
        assert len(payloads) == 3
        assert payloads[1]["alerts"][0]["family"] == "space"
        assert not payloads[-1]["alerts"]
        assert all("description" not in r and "message" not in r for r in payloads)


def test_real_loopback_http():
    stats = run(40, 4)
    assert stats["devices"] == stats["accepted"] == 40
    assert stats["active"] == 2
