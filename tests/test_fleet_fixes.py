"""End-to-end v4.2 tests. All device writes are replaced by fakes."""

from contextlib import closing
from dataclasses import replace
import json
from unittest.mock import Mock
import pytest
from fastapi.testclient import TestClient
from fleet_validation import isolated
from pulse import hub, telemetry, windows, workflow, uplink, support
from pulse.fleet_policy import FRESH
from pulse.store import now, token
from pulse.uplink import Publisher, Sender
from pulse.workflow import Operations
from test_central_review import central as central


@pytest.fixture()
def ops(tmp_path, monkeypatch):
    with closing(Operations(tmp_path)) as service:
        service.allow_search = True
        monkeypatch.setattr(windows, "search_permission", lambda: None)
        monkeypatch.setattr(
            windows.SearchStart,
            "start",
            Mock(side_effect=AssertionError("unapproved OS call")),
        )
        yield service


def observe(ops, scene, t):
    data, health = telemetry.synth(scene, t)
    return ops.window(ops.store.get("alias"), "live", "windows", data, health), data[-1]


def quiet(ops, scene, stamp):
    event, _ = observe(ops, scene, stamp)
    observe(ops, "healthy", stamp + 960)
    observe(ops, "healthy", stamp + 1020)
    cid = event["cases"][0]
    assert ops.store.case(cid)["status"] == "quiet"
    return cid


@pytest.mark.parametrize(
    "scene,age,eligible",
    [
        ("burst", 3 * 86400, True),
        ("services", 3 * 86400, True),
        ("burst", 86401, True),
        ("services", 86401, True),
        ("burst", 86000, False),
        ("services", 86000, False),
        ("storage", 3 * 86400, False),
        ("power", 3 * 86400, False),
        ("injection", 3 * 86400, False),
    ],
)
def test_age_policy_matches_both_local_and_central(ops, scene, age, eligible):
    t = now()
    sender = Sender("http://127.0.0.1", "WIN-42", "1" * 64)
    pub = ops.publisher = Publisher(ops.store, sender, ops.central_decision)
    cid = quiet(ops, scene, t - age)
    result, s = observe(ops, "approval", t)
    search = ops.store.case(result["cases"][0])
    assert (search["status"] == "approval") == eligible
    assert pub.enqueue(s)
    record = json.loads(ops.store.rows("SELECT body FROM fleet_buffer")[0]["body"])
    assert bool(record["review"]) == eligible
    assert any(a["episode"] == cid for a in record["alerts"]) != eligible
    assert ops.store.rows(
        "SELECT status,paused_at FROM requests WHERE monitor_id=?", cid
    ) == [dict(status="Open", paused_at=None)]
    assert not ops.store.rows("SELECT * FROM claims")
    if eligible:
        assert record["tickets"][0]["episode"] == cid
        assert (
            ops.decide(search["cid"], search["nonce"], "reject")["status"] == "review"
        )


@pytest.mark.parametrize("scene,attribute", [("burst", "app"), ("services", "scm")])
def test_single_event_restarts_quiet_period(ops, scene, attribute):
    t = now()
    cid = quiet(ops, scene, t - 260000)
    data, h = telemetry.synth("healthy", t - 180)
    data[-1] = replace(data[-1], **{attribute: 1})
    ops.window(ops.store.get("alias"), "live", "windows", data, h)
    assert ops.store.case(cid)["last_event"] == t - 180
    observe(ops, "healthy", t - 120)
    observe(ops, "healthy", t - 60)
    result, _ = observe(ops, "approval", t)
    assert "competing" in ops.store.case(result["cases"][0])["gate"].lower()


def closing_payload(r):
    return {
        k: r[k]
        for k in ("device", "episode", "ref", "revision", "family", "last_event")
    } | {"confirmed": True}


@pytest.mark.parametrize("scene", ["burst", "services", "storage", "power"])
def test_close_from_hub_is_scoped_and_confirmed(ops, central, scene):
    db, c, sender = central
    pub = ops.publisher = Publisher(ops.store, sender)
    t = now()
    event, _ = observe(ops, scene, t - 265000)
    cid = event["cases"][0]
    # Simulate an earlier incident still in the central inventory.
    record = ops.store.case(cid)
    sample = telemetry.synth(scene, t - 180)[0][-1]
    pub.enqueue(sample)
    assert pub.drain()
    observe(ops, "healthy", t - 120)
    _, s = observe(ops, "healthy", t - 60)
    assert pub.enqueue(s) and pub.drain()
    info = c.get("/v1/overview").json()
    assert info["active"] == int(scene in ("storage", "power"))
    op = closing_payload(info["tickets"][0])
    assert op["episode"] == cid and record["kind"] == op["family"]
    url = "/v1/tickets/close"
    assert (
        c.post(
            url, json=op, headers={"Authorization": "Bearer " + sender.token}
        ).status_code
        == 403
    )
    for change in [
        {"confirmed": False},
        {"revision": 99},
        {"episode": "DP-11111111111111"},
        {"device": "PC-WRONG"},
    ]:
        assert c.post(url, json=op | change).status_code == 409
    assert c.post(url, json=op).json() == {"queued": True}
    assert c.post(url, json=op).status_code == 409
    assert ops.store.rows("SELECT status FROM requests")[0]["status"] == "Open"
    assert pub.enqueue(replace(s, t=t)) and pub.drain()
    case = support.describe(ops.store, None, op["ref"], t)
    assert case["status"] == "Closed" and case["history"][-1]["actor"] == "Central IT"
    assert pub.enqueue(replace(s, t=t + 60)) and pub.drain()
    after = c.get("/v1/overview", params={"device": sender.device}).json()
    assert not after["tickets"] and after["active"] == 0
    assert sum("confirmed closure" in e["event"] for e in after["events"]) == 1
    assert not ops.store.rows("SELECT * FROM claims")
    assert not ops.store.rows("SELECT * FROM fleet_close_receipts")
    assert c.post(url, json=op).status_code == 409


def test_recurrence_during_transit_blocks_ticket_closure(ops, central):
    db, c, sender = central
    t = now()
    pub = Publisher(ops.store, sender)
    quiet(ops, "burst", t - 260000)
    s = telemetry.synth("healthy", t - 60)[0][-1]
    pub.enqueue(s)
    pub.drain()
    ticket = c.get("/v1/overview").json()["tickets"][0]
    assert c.post("/v1/tickets/close", json=closing_payload(ticket)).status_code == 200
    pub.enqueue(replace(s, t=t))
    observe(ops, "burst", t)
    assert pub.drain()
    assert ops.store.rows("SELECT status FROM requests")[0]["status"] == "Open"
    assert not ops.store.rows("SELECT * FROM fleet_close_receipts")


@pytest.mark.parametrize("choice", [None, "approve", "reject"])
def test_three_minute_disconnect_preserves_only_undecided(
    ops, central, monkeypatch, choice
):
    db, c, sender = central
    t = now()
    monkeypatch.setattr(workflow, "now", lambda: t)
    monkeypatch.setattr(hub, "time", Mock(time=lambda: t))
    monkeypatch.setattr(uplink, "time", Mock(time=lambda: t))
    pub = ops.publisher = Publisher(ops.store, sender, ops.central_decision)

    def scan():
        data, h = telemetry.synth("approval", t)
        monkeypatch.setattr(telemetry, "capture", lambda: (data[-1], h))
        ids = ops.window(ops.store.get("alias"), "live", "windows", data, h)["cases"]
        assert pub.enqueue(data[-1])
        return ids[0]

    cid = scan()
    assert pub.drain()

    def pending():
        return c.get("/v1/overview").json()["reviews"]

    first = pending()[0]
    answer = {
        k: first[k] for k in ("request_id", "episode", "expires", "device")
    } | dict(decision=choice or "approve", action="start_search")
    if choice:
        assert c.post("/v1/decision", json=answer).status_code == 200
    for _ in range(4):
        t += 60
        assert scan() == cid
    assert not pending()
    assert pub.drain()  # oldest reading is 180 seconds old
    assert not pending()
    while pub.drain():
        pass
    assert not ops.store.rows("SELECT * FROM claims")
    if choice:
        assert not pending()
        assert c.post("/v1/decision", json=answer).status_code == 409
        return
    assert pending()[0]["request_id"] == first["request_id"]
    assert pending()[0]["expires"] == first["expires"]
    assert c.post("/v1/decision", json=answer).status_code == 200
    start = Mock(return_value="Start requested")
    monkeypatch.setattr(windows.SearchStart, "start", start)
    verify = Mock(return_value=True)
    monkeypatch.setattr(windows.SearchStart, "verify", verify)
    t += 60
    scan()
    payload = json.loads(ops.store.rows("SELECT body FROM fleet_buffer")[0]["body"])
    assert pub.drain()
    assert ops.store.case(cid)["status"] == "recovered"
    assert sender.submit(hub.Report(**payload)) is None
    assert start.call_count == 1 and verify.call_count == 2
    assert len(ops.store.rows("SELECT * FROM claims")) == 1


def test_freshness_never_revives_abandoned_or_expired_requests(central):
    db, c, sender = central
    t = now()
    episode = "DP-ABCDEF01234567"
    p = hub.Report(
        device=sender.device,
        seq=1,
        cpu=23,
        ram=30,
        free=60,
        observed=t,
        partial=False,
        alerts=[dict(family="search", episode=episode, severity="P3")],
        review=dict(
            episode=episode, action="start_search", request_id=token(), expires=t + 900
        ),
    )
    db.push(p, sender.token, t)
    assert db.view(t + FRESH + 1)["reviews"] == []
    db.push(
        p.model_copy(update=dict(seq=2, partial=True, review=None)), sender.token, t
    )
    db.push(p.model_copy(update=dict(seq=3)), sender.token, t)
    assert not db.view(t)["reviews"]
    assert not db.view(t + 901)["reviews"]


@pytest.fixture
def groups():
    with isolated() as db:
        op = "op-" + token()
        with TestClient(
            hub.app_for(db, op), headers={"Authorization": "Bearer " + op}
        ) as c:
            keys = {}

            def send(i, apps, at, seq=1):
                device = f"WIN-{i:05d}"
                if device not in keys:
                    keys[device] = db.enroll(device)
                r = hub.Report(
                    device=device,
                    observed=at,
                    seq=seq,
                    cpu=20,
                    ram=34,
                    free=56,
                    partial=False,
                    alerts=[
                        dict(
                            family="crash",
                            severity="P2",
                            components=apps,
                            episode=f"DP-{i:014X}",
                        )
                    ],
                )
                db.push(r, keys[device], now())
                return keys[device]

            yield db, c, send


def test_stale_crash_does_not_move_current_group(groups):
    db, c, send = groups
    t = now()
    for i in range(20):
        send(i, ["Editor.exe"], t - 20)
    send(20, ["Editor.exe"], t - 3600)
    for i in range(21, 41):
        send(i, ["EDITOR.EXE"], t)
    v = c.get("/v1/overview").json()
    assert v["active"] == 41 and v["queue_count"] == 2
    assert sorted(r["members"] for r in v["rows"]) == [1, 40]
    send(42, ["Editor.exe"], t - 3550)
    assert sorted(r["members"] for r in db.view(t)["rows"]) == [2, 40]


def test_multiple_apps_share_one_case_and_one_history_per_device(groups):
    db, c, send = groups
    t = now()
    send(1, ["Editor.exe"], t)
    send(2, ["Teams.exe"], t)
    key = send(3, ["editor.exe", "teams.exe"], t)

    def view(**kw):
        return c.get("/v1/overview", params=kw).json()

    state = view()
    assert state["active"] == state["urgent"] == 3 and state["queue_count"] == 2
    assert state["groups"] == [{"family": "crash", "devices": 3}]
    assert {r["component"].lower(): r["members"] for r in state["rows"]} == {
        "editor.exe": 2,
        "teams.exe": 2,
    }
    for row in state["rows"]:
        assert "WIN-00003" in [r["device"] for r in view(parent=row["parent"])["rows"]]
    url = "/v1/groups/ack"

    def ack(r):
        return dict(parent=r["parent"], snapshot=r["snapshot"], confirmed=True)

    a, b = state["rows"]
    assert (
        c.post(url, json=ack(a), headers={"Authorization": "Bearer " + key}).status_code
        == 403
    )
    assert c.post(url, json=ack(a) | {"confirmed": False}).status_code == 409
    assert c.post(url, json=ack(a)).json() == {"acknowledged": 2}
    assert c.post(url, json=ack(a)).status_code == 409
    assert c.post(url, json=ack(b)).status_code == 409
    second = next(r for r in view()["rows"] if r["parent"] == b["parent"])
    assert c.post(url, json=ack(second)).json() == {"acknowledged": 1}
    assert view()["active"] == 3
    for i in range(1, 4):
        events = view(device=f"WIN-{i:05d}")["events"]
        assert sum("Acknowledged via" in e["event"] for e in events) == 1


def test_ack_all_across_pages_and_changed_membership(groups):
    db, c, send = groups
    t = now()
    for i in range(54):
        send(i, ["Editor.exe"], t)
    row = c.get("/v1/overview").json()["rows"][0]
    body = dict(parent=row["parent"], snapshot=row["snapshot"], confirmed=True)
    send(54, ["Editor.exe"], t)
    assert c.post("/v1/groups/ack", json=body).status_code == 409
    refreshed = c.get("/v1/overview").json()["rows"][0]
    assert refreshed["open_members"] == 55
    assert c.post(
        "/v1/groups/ack", json=body | {"snapshot": refreshed["snapshot"]}
    ).json() == {"acknowledged": 55}
    with db.tx() as q:
        assert (
            q("SELECT COUNT(*) AS n FROM fleet_events WHERE rev=2").fetchone()["n"]
            == 55
        )


def test_first_report_is_already_quiet(ops, central):
    db, c, sender = central
    pub = Publisher(ops.store, sender)
    t = now()
    quiet(ops, "burst", t - 260000)
    s = telemetry.synth("healthy", t - 60)[0][-1]
    assert pub.enqueue(s) and pub.drain()
    ticket = c.get("/v1/overview").json()["tickets"][0]
    assert c.post("/v1/tickets/close", json=closing_payload(ticket)).status_code == 200
    for stamp in (t, t + 60):
        assert pub.enqueue(replace(s, t=stamp)) and pub.drain()
    state = c.get("/v1/overview", params={"device": sender.device}).json()
    assert not state["tickets"] and not state["active"]
    assert len(state["events"]) == 2
    assert all(
        e["episode"] == ticket["episode"] and ticket["ref"] in e["event"]
        for e in state["events"]
    )


def test_local_resolution_removes_standalone_offer(ops, central):
    db, c, sender = central
    pub = Publisher(ops.store, sender)
    t = now()
    quiet(ops, "services", t - 260000)
    s = telemetry.synth("healthy", t - 60)[0][-1]
    assert pub.enqueue(s) and pub.drain()
    ticket = c.get("/v1/overview").json()["tickets"][0]
    with ops.store.db() as con:
        con.execute("UPDATE requests SET status='Closed' WHERE ref=?", (ticket["ref"],))
    assert pub.enqueue(replace(s, t=t)) and pub.drain()
    assert not c.get("/v1/overview").json()["tickets"]
    assert c.post("/v1/tickets/close", json=closing_payload(ticket)).status_code == 409


def test_one_fresh_crash_at_preflight_cancels_approved_start(ops, monkeypatch):
    t = now()
    old = quiet(ops, "burst", t - 260000)
    ids, s = observe(ops, "approval", t)
    r = ops.store.case(ids["cases"][0])
    assert r["status"] == "approval"
    monkeypatch.setattr(
        telemetry, "capture", lambda: (replace(s, app=1), {"unexpected_24h": 0})
    )
    result = ops.decide(r["cid"], r["nonce"], "approve")
    assert result["status"] == "review"
    assert ops.store.case(old)["last_event"] == t
    assert not ops.store.rows("SELECT * FROM claims")
    windows.SearchStart.start.assert_not_called()


@pytest.mark.parametrize("choice", [None, "approve", "reject"])
def test_legacy_interrupted_review_requires_exact_identity_and_no_decision(
    central, choice
):
    db, c, sender = central
    t = now()
    episode = "DP-ABCDEF01234567"
    request_id = token()
    p = hub.Report(
        device=sender.device,
        seq=1,
        observed=t - 240,
        cpu=20,
        ram=39,
        free=30,
        partial=False,
        alerts=[dict(family="search", episode=episode, severity="P3")],
        review=dict(
            episode=episode,
            action="start_search",
            request_id=request_id,
            expires=t + 400,
        ),
    )
    db.push(p, sender.token, t - 240)
    db.push(p.model_copy(update=dict(seq=2, observed=t - 180)), sender.token, t)
    # Existing v4.1 data with the review ended at the receipt time of the delayed scan.
    with db.tx(True) as q:
        q(
            "UPDATE fleet_reviews SET ended=?, choice=?, decided=? WHERE request_id=?",
            (t, choice, t - 220 if choice else None, request_id),
        )
    assert sender.submit(p.model_copy(update=dict(seq=3, observed=t))) is None
    reviews = c.get("/v1/overview").json()["reviews"]
    assert [r["request_id"] for r in reviews] == ([] if choice else [request_id])
    assert all(r["expires"] == t + 400 for r in reviews)


def test_v41_group_upgrade_expands_apps_once_and_preserves_acknowledgement(groups):
    from pulse.groups import bootstrap

    db, c, send = groups
    t = now()
    send(1, ["Editor.exe"], t)
    send(2, ["Teams.exe"], t)
    send(3, ["Editor.exe", "Teams.exe"], t)
    db.acknowledge(hub.Ack(device="WIN-00001", family="crash", revision=1), t)
    with db.tx(True) as q:
        # Rebuild just the pre-upgrade schema contents for these three records.
        q(
            "INSERT INTO fleet_members SELECT device,parent,episode FROM fleet_apps WHERE device<>'WIN-00003'"
        )
        q("DELETE FROM fleet_apps")
        q("DELETE FROM fleet_windows")
        q("DELETE FROM fleet_upgrades")
        bootstrap(q)
        bootstrap(q)
    result = c.get("/v1/overview").json()
    assert result["active"] == 3 and result["queue_count"] == 2
    assert {
        row["component"]: (row["members"], row["open_members"])
        for row in result["rows"]
    } == {"Editor.exe": (2, 1), "Teams.exe": (2, 2)}
    assert db.view(t, device="WIN-00001")["rows"][0]["state"] == "Acknowledged"
